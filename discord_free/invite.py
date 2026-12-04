"""🤝 招待キャンペーン（パネル「招待キャンペーン」・/setup の「🤝 招待キャンペーン」）。

- サーバーにいる人が、パネルの「🔗 自分の招待リンク」で自分専用の招待リンクを作る（ボットが作る・期限なし）。
- 新しく入った人が、お店で合計 MIN_YEN 円以上（支払い済み・実行中・完了。無料の注文は数えない）買ったら、
  招待した人と入った人の両方に PCT% 引きクーポン（種類 inv10・コード IV-…・COUPON_DAYS 日）を1枚ずつ渡す（DM と「📊 招待の状況」）。
- だれの招待で入ったか：ボットはメンバー一覧を読む権限（GUILD_MEMBERS intent）を持っていないので、入った瞬間は分からない。
  そのかわり、1分ごとに招待リンクの「使われた回数」を見て、増えたら「この時間のあいだに、このリンクで1人入った」（枠）を記録する。
  入った人がボットのボタン・コマンドを初めて使ったとき、その人の「サーバーに入った時刻」が枠の時間に入っていれば、その招待とみなす。
  同じ時間に別の人の招待リンクの枠が重なっていて決められないときは、紐づけない（管理者が「✍️ 手動で紐づけ」できる）。
- 不正よけ：キャンペーン開始より前に入った人・作ってから ACCOUNT_MIN_DAYS 日未満のアカウント・入る前にお店で注文していた人・
  前にボットを使っていた人（出て入り直し）は対象外。自分で自分は招待できない。招待した人が受け取るのは30日で INVITER_MONTH_MAX 枚まで
  （入った人はいつでも受け取れる）。クーポンの発行は「invite:入った人:new / :by」で1回だけ（二重に出さない）。
- データは PAYPAY_DATA_DIR の discord_free_invite.json（権限600）。招待リンクの URL はコード・ドキュメントに書かない（実行時に Discord から受け取る）。
"""
from __future__ import annotations

import json
import os
import threading
import time

import discord

from discord_free.core import COUPON_HOWTO

MIN_YEN = 200
PCT = 10
COUPON_KIND = "inv10"
COUPON_DAYS = 30
ACCOUNT_MIN_DAYS = 7
INVITER_MONTH_MAX = 5
SLOT_KEEP = 30 * 86400      # 「1人入った」の枠を覚えておく長さ
SLACK = 5.0                 # 時刻のずれの余裕（秒）
REJOIN_GRACE = 120.0        # 入った時刻より、これだけ前にボットを使っていたら「前からいた人」
PAID_STATES = ("paid", "starting", "started", "done")
DISCORD_EPOCH_MS = 1420070400000
COLOR = 0x2ECC71
DENIED = "この操作は管理者だけができます。"


def account_created(uid: int) -> float:
    """Discord の ID から、アカウントを作った時刻（UNIX 秒）。"""
    return ((int(uid) >> 22) + DISCORD_EPOCH_MS) / 1000.0


class Store:
    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._d: dict = {"on": False, "started": 0.0, "codes": {}, "by_user": {}, "polled": 0.0,
                         "slots": [], "seen": {}, "links": {}}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k in self._d and type(v) is type(self._d[k]):
                            self._d[k] = v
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

    # ---- スイッチ
    @property
    def on(self) -> bool:
        return bool(self._d["on"])

    @property
    def started(self) -> float:
        return float(self._d["started"] or 0)

    def set_on(self, on: bool, now: float | None = None) -> None:
        with self._lock:
            self._d["on"] = bool(on)
            if on and not self._d["started"]:
                self._d["started"] = time.time() if now is None else now   # 最初に始めた時刻（これより前に入った人は対象外）
            self._save()

    # ---- 招待リンク
    def code_of(self, uid: int) -> str | None:
        with self._lock:
            return self._d["by_user"].get(str(uid))

    def put_code(self, uid: int, code: str, uses: int = 0, now: float | None = None) -> None:
        with self._lock:
            now = time.time() if now is None else now
            self._d["codes"][code] = {"inviter": int(uid), "uses": int(uses), "created": now}
            self._d["by_user"][str(uid)] = code
            self._save()

    def tracked(self) -> bool:
        with self._lock:
            return bool(self._d["codes"])

    def poll_update(self, invites: dict, now: float | None = None) -> int:
        """招待リンクの使われた回数 {コード: 回数}（サーバーの全部）。増えた分だけ「1人入った」の枠を足す。戻り値は足した数。
        見つからなくなったリンク（消された）は、その人の「自分のリンク」から外す（次に押したら作り直す）。"""
        now = time.time() if now is None else now
        added = 0
        with self._lock:
            prev_poll = float(self._d["polled"] or 0)
            for code, c in list(self._d["codes"].items()):
                if code not in invites:
                    if self._d["by_user"].get(str(c["inviter"])) == code:
                        del self._d["by_user"][str(c["inviter"])]
                    del self._d["codes"][code]
                    continue
                cur = int(invites[code])
                if cur > int(c["uses"]):
                    frm = max(prev_poll, float(c.get("created") or 0)) if prev_poll else float(c.get("created") or 0)
                    for _ in range(min(cur - int(c["uses"]), 50)):
                        self._d["slots"].append({"code": code, "inviter": int(c["inviter"]), "from": frm, "to": now, "claimed": 0})
                        added += 1
                c["uses"] = cur
            self._d["slots"] = [s for s in self._d["slots"] if now - float(s["to"]) < SLOT_KEEP]
            self._d["polled"] = now
            self._save()
        return added

    # ---- 入った人
    def seen(self, uid: int, now: float | None = None) -> float:
        """ボットを初めて使った時刻（覚えていなければ今を記録して返す）。"""
        now = time.time() if now is None else now
        with self._lock:
            k = str(uid)
            if k not in self._d["seen"]:
                self._d["seen"][k] = now
                if len(self._d["seen"]) > 50_000:   # 念のため（古いものから）
                    for old in sorted(self._d["seen"], key=self._d["seen"].get)[:5_000]:
                        del self._d["seen"][old]
                self._save()
            return float(self._d["seen"][k])

    def link_of(self, uid: int) -> dict | None:
        with self._lock:
            v = self._d["links"].get(str(uid))
            return dict(v) if v else None

    def candidates(self, uid: int, joined: float) -> list[dict]:
        with self._lock:
            return [s for s in self._d["slots"] if not s["claimed"] and int(s["inviter"]) != int(uid)
                    and float(s["from"]) - SLACK <= joined <= float(s["to"]) + SLACK]

    def match(self, uid: int, joined: float, prior_orders: bool = False, now: float | None = None) -> dict | None:
        """入った人を、招待した人に紐づける。戻り値は新しく作った記録（紐づけなかったら None）。
        対象外（入り直し・新しすぎるアカウント・前に注文していた）でも、枠は使い切って記録を残す（state=void）。"""
        now = time.time() if now is None else now
        with self._lock:
            if not self.on or str(uid) in self._d["links"] or joined < self.started:
                return None
            cands = self.candidates(uid, joined)
            if not cands or len({int(s["inviter"]) for s in cands}) != 1:
                return None   # 無い・2人以上の候補が重なって決められない
            slot = cands[0]
            slot["claimed"] = int(uid)
            first_seen = float(self._d["seen"].get(str(uid), now))
            why = ""
            if first_seen < joined - REJOIN_GRACE:
                why = "前からボットを使っていた（入り直し）"
            elif prior_orders:
                why = "入る前に注文していた"
            elif joined - account_created(uid) < ACCOUNT_MIN_DAYS * 86400:
                why = f"作って{ACCOUNT_MIN_DAYS}日未満のアカウント"
            rec = {"inviter": int(slot["inviter"]), "joined": float(joined), "at": now, "state": "void" if why else "waiting",
                   "why": why, "how": "auto", "coupons": {}}
            self._d["links"][str(uid)] = rec
            self._save()
            return dict(rec)

    def link_manual(self, uid: int, inviter: int, now: float | None = None) -> dict:
        """管理者が手で紐づける（自動で決められなかったとき）。前の記録は上書き（もう渡したクーポンはそのまま）。"""
        now = time.time() if now is None else now
        if int(uid) == int(inviter):
            raise ValueError("自分で自分は招待できません。")
        with self._lock:
            old = self._d["links"].get(str(uid)) or {}
            if old.get("state") == "done":
                raise ValueError("この人のクーポンは、もう渡してあります。")
            rec = {"inviter": int(inviter), "joined": float(old.get("joined") or now), "at": now, "state": "waiting",
                   "why": "", "how": "manual", "coupons": dict(old.get("coupons") or {})}
            self._d["links"][str(uid)] = rec
            self._save()
            return dict(rec)

    def waiting(self) -> list[tuple[int, dict]]:
        with self._lock:
            return [(int(k), dict(v)) for k, v in self._d["links"].items() if v.get("state") == "waiting"]

    def inviter_given(self, inviter: int, now: float | None = None, days: int = 30) -> int:
        """招待した人が、この30日に受け取ったクーポンの数。"""
        now = time.time() if now is None else now
        with self._lock:
            return sum(1 for v in self._d["links"].values() if int(v.get("inviter", 0)) == int(inviter)
                       and v.get("coupons", {}).get("by") and now - float(v.get("done_at") or 0) < days * 86400)

    def mark_done(self, uid: int, coupons: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            v = self._d["links"][str(uid)]
            v["coupons"] = {**v.get("coupons", {}), **{k: c for k, c in coupons.items() if c}}
            v["state"] = "done"
            v["done_at"] = now
            self._save()

    def of_inviter(self, inviter: int) -> list[tuple[int, dict]]:
        with self._lock:
            rows = [(int(k), dict(v)) for k, v in self._d["links"].items() if int(v.get("inviter", 0)) == int(inviter)]
        return sorted(rows, key=lambda kv: -kv[1].get("at", 0))

    def all_links(self) -> list[tuple[int, dict]]:
        with self._lock:
            rows = [(int(k), dict(v)) for k, v in self._d["links"].items()]
        return sorted(rows, key=lambda kv: -kv[1].get("at", 0))

    def counts(self) -> dict:
        with self._lock:
            links = list(self._d["links"].values())
            return {"links": len(links), "done": sum(1 for v in links if v.get("state") == "done"),
                    "waiting": sum(1 for v in links if v.get("state") == "waiting"),
                    "void": sum(1 for v in links if v.get("state") == "void"),
                    "codes": len(self._d["codes"]), "open_slots": sum(1 for s in self._d["slots"] if not s["claimed"])}


def paid_total(orders: list[dict], since: float) -> int:
    """入ってからの支払い済みの合計（無料・未払い・失敗・返金は数えない）。"""
    return sum(int(o.get("amount") or 0) for o in orders
               if o.get("state") in PAID_STATES and float(o.get("created") or 0) >= since - SLACK)


# ---------------------------------------------------------------- 表示
STATE_JA = {"waiting": f"⏳ {MIN_YEN}円の購入待ち", "done": "🎁 クーポンを渡しました", "void": "🚫 対象外"}


def panel_text(store: Store) -> str:
    head = "## 🤝 招待キャンペーン\n"
    if not store.on:
        return head + "いまはお休み中です。始まったら、このパネルでお知らせします。"
    return (head +
            "お友だちをこのサーバーに招待してください！\n"
            f"招待した人が、お店で合計 **{MIN_YEN}円以上** 買ったら、**あなたとお友だちの両方**に "
            f"**{PCT}%引きクーポン**をプレゼントします🎁\n"
            "① 下の「🔗 自分の招待リンク」で、あなた専用のリンクを作る\n"
            "② そのリンクをお友だちに送る（お友だちは、そのリンクからサーバーに入る）\n"
            f"③ お友だちが合計{MIN_YEN}円以上買うと、2人にクーポンが届きます（DM と「📊 招待の状況」）\n"
            f"-# クーポンの有効期限は{COUPON_DAYS}日。各ゲームの支払い画面の「🎟 クーポンを使う」で選べます（1回の注文に1枚）。\n"
            f"-# 対象：キャンペーンが始まってから初めて入った人。作って{ACCOUNT_MIN_DAYS}日未満のアカウント・出て入り直した人は対象外です。"
            f"招待した人が受け取れるのは30日で{INVITER_MONTH_MAX}枚までです。\n"
            "-# 入ったお友だちは、お店のボタン（どれでも）を1回押すと、招待が記録されます。")


def _when(ts: float) -> str:
    return time.strftime("%m/%d %H:%M", time.localtime(ts)) if ts else "—"


def status_text(store: Store, uid: int) -> str:
    out = []
    me = store.link_of(uid)
    if me:
        line = f"**あなたを招待した人**：<@{me['inviter']}>（{STATE_JA.get(me['state'], me['state'])}）"
        if me["state"] == "void" and me.get("why"):
            line += f"\n-# 理由：{me['why']}"
        if me.get("coupons", {}).get("new"):
            line += f"\nあなたのクーポン：`{me['coupons']['new']}`"
        out.append(line)
    rows = store.of_inviter(uid)
    code = store.code_of(uid)
    out.append(f"**あなたの招待リンク**：{'作ってあります（「🔗 自分の招待リンク」でもう一度見られます）' if code else 'まだ作っていません'}")
    if rows:
        out.append(f"**あなたが招待した人**（{len(rows)}人）")
        for k, v in rows[:15]:
            c = v.get("coupons", {}).get("by")
            out.append(f"・<@{k}>｜{STATE_JA.get(v['state'], v['state'])}" + (f"｜あなたのクーポン `{c}`" if c else
                                                                               ("｜（今月の上限のため、あなたの分はなし）" if v["state"] == "done" else "")))
    else:
        out.append("まだ、あなたの招待で入った人はいません。")
    return "\n".join(out)[:1900]


def admin_text(store: Store, limit: int = 15) -> str:
    c = store.counts()
    out = [f"**🤝 招待キャンペーン**：{'🟢 実施中' if store.on else '⚪ お休み'}" + (f"（開始 {_when(store.started)}）" if store.started else ""),
           f"招待リンク {c['codes']}本・紐づけ {c['links']}人（クーポン済み {c['done']}・購入待ち {c['waiting']}・対象外 {c['void']}）・"
           f"だれか分からない入室 {c['open_slots']}件"]
    for k, v in store.all_links()[:limit]:
        out.append(f"・<@{k}> ← <@{v['inviter']}>｜{STATE_JA.get(v['state'], v['state'])}"
                   + (f"（{v['why']}）" if v.get("why") else "") + ("・手動" if v.get("how") == "manual" else "") + f"｜{_when(v.get('at', 0))}")
    return "\n".join(out)[:1900]


def reward_texts(invitee: int, inviter: int, new_code: str, by_code: str | None, until: str) -> tuple[str, str]:
    new = (f"🎁 **招待キャンペーン**：お買い上げありがとうございます！<@{inviter}> さんの招待特典として、"
           f"**{PCT}%引きクーポン**をお渡しします。\nコード：`{new_code}`（{until}）\n"
           + COUPON_HOWTO)
    by = (f"🎁 **招待キャンペーン**：あなたが招待した <@{invitee}> さんがお買い物をしてくれました！お礼に **{PCT}%引きクーポン**をお渡しします。\n"
          f"コード：`{by_code}`（{until}）\n" + COUPON_HOWTO) if by_code else ""
    return new, by


# ---------------------------------------------------------------- 画面
def _owner(ia: discord.Interaction) -> bool:
    return ia.user.id in ia.client.cfg.owners


class ManualModal(discord.ui.Modal, title="招待を手動で紐づける"):
    invitee = discord.ui.TextInput(label="入った人のユーザーID", max_length=25)
    inviter = discord.ui.TextInput(label="招待した人のユーザーID", max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        from discord_free import admin
        await admin._run_op(interaction, "invite_link", {"user": self.invitee.value, "inviter": self.inviter.value})


class InvitePanel(discord.ui.View):
    """招待キャンペーンのパネル（置く用・常駐用で共通）。リンク・状況はだれでも、ほかは管理者だけ。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔗 自分の招待リンク", style=discord.ButtonStyle.success, custom_id="invite:mine", row=0)
    async def mine(self, interaction: discord.Interaction, _b):
        await interaction.client.invite_mine(interaction)

    @discord.ui.button(label="📊 招待の状況", style=discord.ButtonStyle.primary, custom_id="invite:status", row=0)
    async def status(self, interaction: discord.Interaction, _b):
        await interaction.response.send_message(status_text(interaction.client.invites, interaction.user.id), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="👤 マイページ", style=discord.ButtonStyle.secondary, custom_id="free:mypage", row=0)
    async def mypage(self, interaction: discord.Interaction, _b):
        await interaction.client.show_mypage(interaction)

    @discord.ui.button(label="🔛 開始／お休み", style=discord.ButtonStyle.secondary, custom_id="invite:toggle", row=1)
    async def toggle(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        from discord_free import admin
        await admin._run_op(interaction, "invite_set", {"state": "off" if interaction.client.invites.on else "on"})

    @discord.ui.button(label="📋 招待の一覧", style=discord.ButtonStyle.secondary, custom_id="invite:list", row=1)
    async def list_(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        from discord_free import admin
        await admin._run_op(interaction, "invite_list", {})

    @discord.ui.button(label="✍️ 手動で紐づけ", style=discord.ButtonStyle.secondary, custom_id="invite:manual", row=1)
    async def manual(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_modal(ManualModal())
