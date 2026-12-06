"""💬 コミュニティ（雑談・自己紹介・売りたいもの・スクショ）：discord_free/community.py とボットのつなぎ。"""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from discord_free import bot as B
from discord_free import community as C
from discord_free import core
from discord_free import support as S

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333
INV = "https://discord" + ".gg/abcdef"


class Basics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_links_and_listing_check(self):
        self.assertTrue(C.has_invite("見てね " + INV))
        self.assertFalse(C.has_invite("にゃんこ楽しい"))
        self.assertTrue(C.has_link("http://example.com"))
        self.assertEqual(C.check_listing("石垢", "500円", "説明", ""), "")
        self.assertIn("商品名", C.check_listing("", "500円", "", ""))
        self.assertIn("値段", C.check_listing("石垢", "", "", ""))
        self.assertIn("リンク", C.check_listing("石垢", "500円", "こちら https://x.example/", ""))

    def test_store_limits_reports_and_mode(self):
        path = os.path.join(self.tmp.name, "c.json")
        st = C.Store(path)
        now = 1_000_000.0
        ids = []
        for _ in range(C.MARKET_MAX):
            self.assertEqual(st.can_list(U1, now), "")
            ids.append(st.add_listing(U1, "a", "1円", "", "", now)["id"])
        self.assertIn("件まで", st.can_list(U1, now))                           # 同時に出せるのは MARKET_MAX 件
        for lid in ids:
            st.remove_listing(lid)
        for _ in range(C.MARKET_DAY - C.MARKET_MAX):
            st.add_listing(U1, "a", "1円", "", "", now)
        self.assertIn("1日", st.can_list(U1, now + 10))                          # 取り下げても1日の数は減らない
        self.assertEqual(st.can_list(U1, now + 86401), "")                       # 1日たてば、また出せる
        self.assertTrue(st.report_once("mkABCDEFGH", U2, now))
        self.assertFalse(st.report_once("mkABCDEFGH", U2, now + 5))              # 同じ人の通報は1回だけ
        st.set_intro(U1, 1, 2)
        self.assertEqual(C.Store(path).intro(U1), {"ch": 1, "msg": 2})           # 再起動しても覚えている
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        self.assertRegex(ids[0], r"^mk[A-Za-z0-9]{6,20}$")                       # ボタンの番号の形

    def test_panels_registered(self):
        for k in C.PANEL_KINDS:
            self.assertIn(k, core.PANEL_KINDS)
            self.assertIn(k, B.SETUP_LABELS)
        self.assertLessEqual(len(core.GAMES) + len(B.SETUP_LABELS), 25)
        ids = {c.custom_id for v in (C.IntroPanel(), C.MarketPanel()) for c in v.children}
        self.assertEqual(ids, {"cm:intro", "cm:sell"})
        self.assertEqual([c.custom_id for c in C.WantedPanel().children], ["cm:want"])
        self.assertIn("自己責任", C.wanted_text())
        self.assertIn("自己責任", C.market_text())
        self.assertIn("引き継ぎコード", C.rules_text("media"))                     # 乗っ取りの注意


def fake_bot(tmp, **kw):
    base = dict(settings=S.Settings(os.path.join(tmp, "s.json")), community=C.Store(os.path.join(tmp, "c.json")),
                cfg=SimpleNamespace(owners={OWNER}), dm=AsyncMock(return_value=True), notify=AsyncMock(),
                is_blocked=lambda u: False, _intro_cooldown={}, INTRO_COOLDOWN=B.FreeBot.INTRO_COOLDOWN, admin_ai={},
                _open_names=set(), panels=SimpleNamespace(all=lambda: []), get_channel=lambda cid: None)
    base.update(kw)
    fake = SimpleNamespace(**base)
    for name in ("open_channel_ids", "community_install", "community_intro", "market_post", "market_action", "market_refresh",
                 "_panel_channel", "on_message", "on_message_edit", "_drop_chat_invite", "on_guild_channel_create", "lock_public"):
        setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
    fake._open_channel = B.FreeBot._open_channel
    return fake


def ia(uid=U1, message=None):
    return SimpleNamespace(user=SimpleNamespace(id=uid, display_name="ひな", name="hina", display_avatar=None), message=message,
                           response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()),
                           followup=SimpleNamespace(send=AsyncMock()))


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_once_opens_chat_and_places_panels(self):
        fake = fake_bot(self.tmp.name)
        made = {"cats": [], "chs": {}}
        guild = SimpleNamespace(categories=[SimpleNamespace(name="━━━ 📣 相互宣伝 ━━━", position=5)], default_role="everyone")
        seen_open_names = []

        async def create_category(name, reason=None):
            cat = SimpleNamespace(id=900, name=name, edit=AsyncMock())
            made["cats"].append(cat)
            guild.categories.append(cat)
            return cat

        async def create_text_channel(name, category=None, topic=None, slowmode_delay=0, reason=None):
            seen_open_names.append((name, name in fake._open_names))              # 作る瞬間に「書き込み禁止をかけない」印があるか
            ch = MagicMock()
            ch.id, ch.name, ch.slow, ch.guild = 1000 + len(made["chs"]), name, slowmode_delay, guild
            ch.overwrites_for = lambda role: __import__("discord").PermissionOverwrite()
            ch.set_permissions = AsyncMock()
            ch.send = AsyncMock(return_value=SimpleNamespace(id=7000 + len(made["chs"]), pin=AsyncMock()))
            made["chs"][ch.id] = ch
            return ch
        guild.create_category = create_category
        guild.create_text_channel = create_text_channel
        guild.get_channel = lambda cid: made["chs"].get(cid) or next((c for c in made["cats"] if c.id == cid), None)
        placed = []

        async def place(ch, kind, ready=None):
            placed.append(kind)
        fake._place = place
        text = asyncio.run(fake.community_install(guild))
        self.assertIn("新しく作ったもの", text)
        made["cats"][0].edit.assert_awaited_with(position=6, reason="TN SHOP: コミュニティの並び")   # 相互宣伝の次
        self.assertEqual([c.name for c in made["chs"].values()], [x[1] for x in C.CHANNELS])
        writable = {x[1] for x in C.CHANNELS if x[2]}
        self.assertEqual({n for n, flagged in seen_open_names if flagged}, writable)   # 雑談・スクショだけ印を付けて作る
        self.assertEqual(fake._open_names, set())                                    # 作り終えたら印は外す
        opened = {c.id for c in made["chs"].values() if c.name in writable}
        self.assertEqual(fake.open_channel_ids(), opened)
        for c in made["chs"].values():
            if c.name in writable:
                ow = c.set_permissions.await_args.kwargs["overwrite"]
                self.assertTrue(ow.send_messages and ow.attach_files)                  # 書き込み・画像OK
                c.send.assert_awaited_once()                                           # ルールの案内
                c.send.return_value.pin.assert_awaited()
        self.assertEqual(placed, ["intro", "market", "wanted"])
        self.assertEqual(made["chs"][1000].slow, 5)                                    # 雑談はゆっくりモード
        text2 = asyncio.run(fake.community_install(guild))                             # 2回目
        self.assertIn("もうあった", text2)
        self.assertEqual(len(made["chs"]), len(C.CHANNELS))
        for c in made["chs"].values():
            if c.name in writable:
                c.send.assert_awaited_once()                                           # 案内は1回だけ

    def test_auto_lock_skips_open_channels(self):
        fake = fake_bot(self.tmp.name, tickets=SimpleNamespace(ids=lambda: []))
        fake.settings.set("lock_public", True)
        fake.settings.set("open_channels", [55])
        ch = SimpleNamespace(id=55, name="🗣️｜雑談", guild=None)
        with patch.object(B.support, "lock_channel", AsyncMock()) as lock:
            asyncio.run(fake.on_guild_channel_create(ch))
            fake._open_names.add("📸｜スクショ・自慢")
            asyncio.run(fake.on_guild_channel_create(SimpleNamespace(id=56, name="📸｜スクショ・自慢", guild=None)))
        lock.assert_not_awaited()

    def test_lock_button_skips_open_channels(self):
        fake = fake_bot(self.tmp.name, tickets=SimpleNamespace(ids=lambda: [9]), verified_role=lambda g: None)
        fake.settings.set("open_channels", [55])
        with patch.object(B.support, "lock_all", AsyncMock(return_value=(0, 0, []))) as la:
            asyncio.run(fake.lock_public(SimpleNamespace()))
        self.assertEqual(set(la.await_args.args[2]), {9, 55})                         # チケットと雑談は締めない


class ChatFilter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _msg(self, cid, uid, text):
        return SimpleNamespace(author=SimpleNamespace(bot=False, id=uid), guild=object(), channel=SimpleNamespace(id=cid),
                               content=text, delete=AsyncMock())

    def test_invite_in_chat_is_removed(self):
        fake = fake_bot(self.tmp.name, console_live=lambda: False)
        fake.settings.set("open_channels", [55])
        m = self._msg(55, U1, "うちの鯖きて " + INV)
        asyncio.run(fake.on_message(m))
        m.delete.assert_awaited()
        self.assertIn("相互宣伝", fake.dm.await_args.args[1])
        class Reached(Exception):
            pass

        def past_filter():
            raise Reached()                                                            # 見張りを通り過ぎて、次の処理に来た印
        fake.console_live = past_filter
        for m2 in (self._msg(55, OWNER, INV),                                          # オーナーの招待リンクは消さない
                   self._msg(77, U1, INV),                                             # 雑談以外（ふつうのチャンネル）は見ない
                   self._msg(55, U1, "にゃんこ楽しい")):                                  # 招待リンクでなければ消さない
            with self.assertRaises(Reached):
                asyncio.run(fake.on_message(m2))
            m2.delete.assert_not_awaited()


    def test_edit_into_invite_is_removed(self):
        fake = fake_bot(self.tmp.name)
        fake.settings.set("open_channels", [55])
        m = self._msg(55, U1, "ふつうの話 " + INV)            # あとから招待リンクに書き換えた
        asyncio.run(fake.on_message_edit(None, m))
        m.delete.assert_awaited()
        clean = self._msg(55, U1, "ふつうの話")
        asyncio.run(fake.on_message_edit(None, clean))
        clean.delete.assert_not_awaited()

    def test_blocked_user_cannot_post_intro_or_market(self):
        fake = fake_bot(self.tmp.name)
        fake.is_blocked = lambda u: True
        i = ia()
        asyncio.run(fake.community_intro(i, "ひな", "", "よろしく"))
        i.response.send_message.assert_awaited()
        j = ia()
        asyncio.run(fake.market_post(j, "石垢", "500円", "", ""))
        j.response.send_message.assert_awaited()


class IntroAndMarket(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ch = MagicMock()
        self.ch.id = 10
        self.sent = []

        async def send(content=None, **kw):   # 本物と同じく、本文は1つ目の引数でも渡せる
            kw["content"] = content
            m = SimpleNamespace(id=500 + len(self.sent), jump_url=f"https://discord.com/channels/1/10/{500 + len(self.sent)}")
            self.sent.append((kw, m))
            return m
        self.ch.send = AsyncMock(side_effect=send)
        self.deleted = []
        self.ch.get_partial_message = lambda mid: SimpleNamespace(delete=AsyncMock(side_effect=lambda: self.deleted.append(mid)))

    def tearDown(self):
        self.tmp.cleanup()

    def _fake(self, kind):
        fake = fake_bot(self.tmp.name)
        fake.panels = SimpleNamespace(all=lambda: [(10, 1, kind)])
        fake.get_channel = lambda cid: self.ch if cid == 10 else None
        return fake

    def test_intro_replaces_previous(self):
        fake = self._fake("intro")
        asyncio.run(fake.community_intro(ia(), "ひな", "にゃんこ", "よろしく！"))
        fake._intro_cooldown = {}                                                      # 連投よけは別のテスト。ここは書き直しを見る
        asyncio.run(fake.community_intro(ia(), "ひな", "ツム", "書き直し"))
        self.assertEqual(len(self.sent), 2)
        kw, _m = self.sent[1]
        self.assertEqual(next(f.value for f in kw["embed"].fields if f.name == C.INTRO_WHO), "ひな（@hina）")   # 数字ではなく名前
        self.assertNotIn(str(U1), kw["embed"].footer.text)
        self.assertIn(f"<@{U1}>", kw["content"])
        self.assertEqual(kw["view"].children[0].url, f"https://discord.com/users/{U1}")
        self.assertEqual(self.deleted, [500])                                          # 前の自己紹介は消す
        fake._intro_cooldown = {}
        i = ia()
        asyncio.run(fake.community_intro(i, "ひな", "", "鯖きて " + INV))
        self.assertIn("リンク", i.followup.send.await_args.args[0])
        self.assertEqual(len(self.sent), 2)

    def test_market_post_delete_and_report(self):
        fake = self._fake("market")
        i = ia()
        asyncio.run(fake.market_post(i, "石垢", "500円", "説明", "DMください"))
        kw, m = self.sent[0]
        kids = kw["view"].children
        self.assertEqual(kids[0].url, f"https://discord.com/users/{U1}")              # 👤 プロフィールを開く（DM）
        ids = [c.custom_id for c in kids[1:]]
        lid = ids[0].split(":")[2]
        self.assertEqual(ids, [f"mk:del:{lid}", f"mk:rep:{lid}"])
        self.assertEqual(kw["embed"].title, "🛍️ 石垢")
        seller = next(f.value for f in kw["embed"].fields if "出品者" in f.name)
        self.assertEqual(seller, "ひな（@hina）")                                      # 数字ではなく名前の文字
        self.assertNotIn("<@", seller)
        self.assertIn(f"<@{U1}>", kw["content"])                                       # 本文のメンション（タップでプロフィール）
        self.assertEqual(kw["allowed_mentions"].users, False)                           # 通知は飛ばさない
        msg = SimpleNamespace(delete=AsyncMock(), jump_url=m.jump_url)
        other = ia(U2, msg)
        asyncio.run(fake.market_action(other, "del", lid))                              # 他人は取り下げられない
        self.assertIn("本人と管理者", other.response.send_message.await_args.args[0])
        msg.delete.assert_not_awaited()
        asyncio.run(fake.market_action(ia(U1, msg), "rep", lid))                        # 自分の出品は通報できない
        fake.dm.assert_not_awaited()
        asyncio.run(fake.market_action(ia(U2, msg), "rep", lid))                        # 通報 → オーナーに DM
        self.assertEqual(fake.dm.await_args.args[0], OWNER)
        self.assertIn("通報", fake.dm.await_args.args[1])
        n = fake.dm.await_count
        again = ia(U2, msg)
        asyncio.run(fake.market_action(again, "rep", lid))                              # 2回目は DM しない
        self.assertEqual(fake.dm.await_count, n)
        asyncio.run(fake.market_action(ia(OWNER, msg), "del", lid))                     # 管理者は取り下げられる
        msg.delete.assert_awaited()
        self.assertIsNone(fake.community.listing(lid))
        gone = ia(U1, msg)
        asyncio.run(fake.market_action(gone, "del", lid))
        self.assertIn("もうありません", gone.response.send_message.await_args.args[0])

    def test_wanted_is_separate_from_selling(self):
        fake = self._fake("wanted")
        for _ in range(C.MARKET_MAX):                                                  # 買いたいを上限まで出しても
            asyncio.run(fake.market_post(ia(), "石垢", "1000円まで", "", "", kind="buy"))
        kw, _m = self.sent[0]
        self.assertTrue(kw["embed"].title.startswith("🔎 買いたい："))
        self.assertEqual(kw["embed"].fields[0].name, "💴 予算")
        i = ia()
        asyncio.run(fake.market_post(i, "石垢", "1000円まで", "", "", kind="buy"))
        self.assertIn("募集", i.followup.send.await_args.args[0])                     # 買いたいの上限
        self.assertEqual(fake.community.can_list(U1, None, "sell"), "")               # 売りたいは別に数える
        j = ia()
        asyncio.run(fake.market_post(j, "a", "1円", "", ""))                            # 売りたいのチャンネルが無い
        self.assertIn("見つかりません", j.followup.send.await_args.args[0])

    def test_names_refresh_rewrites_intros_and_ads(self):
        import discord

        from discord_free import promo as PR
        fake = self._fake("intro")
        fake.promos = PR.Store(os.path.join(self.tmp.name, "p.json"))
        old = discord.Embed(title="🙋 ひな", description="よろしく")              # 前の形：下に ID の数字
        old.add_field(name="🎮 好きなゲーム", value="にゃんこ")
        old.set_footer(text=f"ひな（{U1}）")
        msg = SimpleNamespace(embeds=[old], edit=AsyncMock())
        self.ch.fetch_message = AsyncMock(return_value=msg)
        fake.community.set_intro(U1, 10, 77)
        pid = fake.promos.add("mutual", U2, "S鯖", "https://discord" + ".gg/abc12", "紹介文です。よろしくお願いします")
        fake.promos.update(pid, state="approved", posted="https://discord.com/channels/1/10/88")
        ad_edits = {}

        def partial(mid):
            async def edit(**kw):
                ad_edits[mid] = kw
            return SimpleNamespace(edit=edit)
        self.ch.get_partial_message = partial
        fake.fetch_user = AsyncMock(side_effect=lambda uid: SimpleNamespace(display_name="ふう" if uid == U2 else "ひな",
                                                                            name="pop" if uid == U2 else "hina"))
        for name in ("names_refresh", "_user_names"):
            setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
        text = asyncio.run(fake.names_refresh(SimpleNamespace(get_member=lambda uid: None)))
        self.assertIn("自己紹介を 1 件", text)
        self.assertIn("宣伝を 1 件", text)
        e = msg.edit.await_args.kwargs["embed"]
        self.assertEqual([f.name for f in e.fields], ["🎮 好きなゲーム", C.INTRO_WHO])   # 中身はそのまま・投稿者を足す
        self.assertEqual(e.fields[-1].value, "ひな（@hina）")
        self.assertNotIn(str(U1), e.footer.text)
        ad = ad_edits[88]
        self.assertEqual(next(f.value for f in ad["embed"].fields if f.name == PR.WHO), "ふう（@pop）")
        self.assertEqual(fake.promos.get(pid)["handle"], "pop")                    # 名前を覚え直す

    def test_who_text_fallbacks(self):
        self.assertEqual(C.who_text({"uid": 1, "name": "ひな", "handle": "hina"}), "ひな（@hina）")
        self.assertEqual(C.who_text({"uid": 1, "name": "hina", "handle": "hina"}), "@hina")
        self.assertEqual(C.who_text({"uid": 1, "name": "", "handle": ""}), "ID 1")

    def test_refresh_rewrites_old_listings(self):
        import discord
        fake = self._fake("market")
        old = fake.community.add_listing(U1, "石垢", "500円", "", "")                  # 名前を覚えていない古い出品
        fake.community.set_posted(old["id"], 10, 900)
        gone = fake.community.add_listing(U2, "消えた", "1円", "", "")
        fake.community.set_posted(gone["id"], 10, 901)
        edits = {}

        def partial(mid):
            async def edit(**kw):
                if mid == 901:
                    raise discord.NotFound(MagicMock(status=404, reason="x"), "gone")
                edits[mid] = kw
            return SimpleNamespace(edit=edit)
        self.ch.get_partial_message = partial
        fake.fetch_user = AsyncMock(return_value=SimpleNamespace(display_name="ひな", name="hina"))
        text = asyncio.run(fake.market_refresh(SimpleNamespace(get_member=lambda uid: None)))
        self.assertIn("1 件", text)
        self.assertEqual(next(f.value for f in edits[900]["embed"].fields if "出品者" in f.name), "ひな（@hina）")
        self.assertEqual(edits[900]["view"].children[0].url, f"https://discord.com/users/{U1}")
        self.assertIsNone(fake.community.listing(gone["id"]))                          # 手で消された出品は忘れる

    def test_market_limits_and_links(self):
        fake = self._fake("market")
        for _ in range(C.MARKET_MAX):
            asyncio.run(fake.market_post(ia(), "a", "1円", "", ""))
        i = ia()
        asyncio.run(fake.market_post(i, "a", "1円", "", ""))
        self.assertIn("件まで", i.followup.send.await_args.args[0])
        j = ia(U2)
        asyncio.run(fake.market_post(j, "a", "1円", "https://x.example/", ""))
        self.assertIn("リンク", j.followup.send.await_args.args[0])
        self.assertEqual(len(self.sent), C.MARKET_MAX)


if __name__ == "__main__":
    unittest.main()
