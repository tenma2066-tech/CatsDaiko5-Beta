"""📣 相互宣伝・有料宣伝・宣伝のお問い合わせ（discord_free/promo.py とボットのつなぎ）と、起動時の操作（boot_ops）。"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import app as A
import paypay_gateway as G
import site_config
from discord_free import bot as B
from discord_free import core, promo
from discord_free import support as S

U1, OWNER = 111111111111111111, 333333333333333333
GOOD = ("TEST鯖", "https://discord" + ".gg/abcDEF12", "ゲームの雑談と代行をしているサーバーです！")


class PromoBasics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_invite_and_fields(self):
        self.assertTrue(promo.invite_ok("https://discord" + ".gg/abcDEF12"))
        self.assertTrue(promo.invite_ok("https://discord" + ".com/invite/abc-12"))
        for bad in ("http://discord" + ".gg/abc12", "https://evil.example/abc12", "https://discord" + ".gg.evil.com/abc12",
                    "discord" + ".gg/abc12", "https://discord" + ".gg/abc12 extra"):
            self.assertFalse(promo.invite_ok(bad), bad)
        self.assertEqual(promo.check_fields(*GOOD), "")
        self.assertIn("サーバー名", promo.check_fields("", GOOD[1], GOOD[2]))
        self.assertIn("招待リンク", promo.check_fields(GOOD[0], "https://x.example/a", GOOD[2]))
        self.assertIn("紹介文", promo.check_fields(GOOD[0], GOOD[1], "短い"))

    def test_price_setting(self):
        st = S.Settings(os.path.join(self.tmp.name, "s.json"))
        self.assertEqual(promo.price(st), promo.PRICE_DEFAULT)
        st.set("promo_price", 800)
        self.assertEqual(promo.price(st), 800)
        st.set("promo_price", 10 ** 9)
        self.assertEqual(promo.price(st), promo.PRICE_MAX)

    def test_store_states_and_file_mode(self):
        path = os.path.join(self.tmp.name, "promo.json")
        st = promo.Store(path)
        m = st.add("mutual", U1, *GOOD)
        p = st.add("paid", U1, *GOOD)
        self.assertEqual((st.get(m)["state"], st.get(p)["state"]), ("pending", "unpaid"))
        self.assertIsNotNone(st.take(p, "unpaid", "pending"))
        self.assertIsNone(st.take(p, "unpaid", "pending"))                     # 2回目は通らない（二重に知らせない）
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        self.assertEqual(promo.Store(path).get(m)["server"], "TEST鯖")         # 再起動しても覚えている
        self.assertRegex(m, r"^pr[A-Za-z0-9]{6,20}$")                          # 確認ボタンの番号の形
        q = st.add("paid", U1, *GOOD)                                           # 払わないままの申し込み
        with patch("discord_free.promo.time.time", return_value=promo.time.time() + promo.UNPAID_KEEP + 5):
            st.add("mutual", U1, *GOOD)                                         # 次の申し込みのときに片づける
        self.assertIsNone(st.get(q))                                            # 払わなかった申し込みは1日で忘れる
        self.assertIsNotNone(st.get(p))                                         # 入金済み（確認待ち）は消さない

    def test_texts_have_no_invite_url_in_code(self):
        self.assertIn("1回 500円", promo.paid_text(500))
        self.assertIn("discord", promo.our_ad("https://discord" + ".gg/zzzz"))
        e = promo.ad_embed({"kind": "paid", "server": "S", "text": "t", "invite": "u", "members": "100"})
        self.assertTrue(e.title.startswith("💰"))

    def test_panels_registered(self):
        for k in promo.KINDS:
            self.assertIn(k, core.PANEL_KINDS)                                  # 起動時に「使わないパネル」として消されない
            self.assertIn(k, B.SETUP_LABELS)
        self.assertLessEqual(len(core.GAMES) + len(B.SETUP_LABELS), 25)        # /setup の選択肢は25まで
        ids = {c.custom_id for v in (promo.MutualPanel(), promo.PaidPanel(), promo.PromoTicketPanel()) for c in v.children}
        self.assertEqual(ids, {"promo:mutual", "promo:paid", "promo:ticket"})


def fake_bot(tmp, **kw):
    st = S.Settings(os.path.join(tmp, "s.json"))
    fake = SimpleNamespace(settings=st, promos=promo.Store(os.path.join(tmp, "p.json")),
                           cfg=SimpleNamespace(owners={OWNER}, guild_id=1), is_blocked=lambda u: False,
                           dm=AsyncMock(return_value=True), notify=AsyncMock(return_value=True),
                           panels=SimpleNamespace(all=lambda: []), get_channel=lambda cid: None, **kw)
    for name in ("promo_apply", "promo_paid", "promo_review", "_promo_to_owners", "_panel_channel", "_our_invite",
                 "promo_install", "_reply"):
        setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
    fake._promo_close_review = B.FreeBot._promo_close_review
    fake.PROMO_PENDING_MAX = B.FreeBot.PROMO_PENDING_MAX
    return fake


def ia(uid=U1):
    return SimpleNamespace(user=SimpleNamespace(id=uid, display_name="こるあ", name="xl10u"), message=None,
                           response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), is_done=lambda: True),
                           followup=SimpleNamespace(send=AsyncMock()))


class PromoFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_mutual_apply_goes_to_owner_with_buttons(self):
        fake = fake_bot(self.tmp.name)
        i = ia()
        asyncio.run(fake.promo_apply(i, "mutual", *GOOD))
        self.assertIn("受け付けました", i.followup.send.await_args.args[0])
        dm = fake.dm.await_args
        self.assertEqual(dm.args[0], OWNER)
        self.assertIn("TEST鯖", dm.args[1])
        self.assertIn("こるあ（@xl10u）", dm.args[1])                             # オーナーへの DM にも名前の文字
        ids = {c.custom_id for c in dm.args[2].children}
        self.assertTrue(any(x.startswith("promo:ok:pr") for x in ids) and any(x.startswith("promo:ng:pr") for x in ids))
        # 確認待ちが上限 → それ以上は受け付けない
        asyncio.run(fake.promo_apply(ia(), "mutual", *GOOD))
        i3 = ia()
        asyncio.run(fake.promo_apply(i3, "mutual", *GOOD))
        self.assertIn("確認待ち", i3.followup.send.await_args.args[0])

    def test_bad_fields_rejected(self):
        fake = fake_bot(self.tmp.name)
        i = ia()
        asyncio.run(fake.promo_apply(i, "mutual", "鯖", "https://evil.example/x", GOOD[2]))
        self.assertIn("招待リンク", i.followup.send.await_args.args[0])
        fake.dm.assert_not_awaited()

    def test_paid_apply_creates_order_then_payment_goes_to_owner(self):
        calls = {}

        def _call(uid, method, path, body=None):
            calls[path] = body
            return 200, {"order": "ORD1", "amount": 500}, None
        free = SimpleNamespace(pay_ready=lambda: True, remember=lambda u: None, shop=SimpleNamespace(_call=_call),
                               order=lambda oid: {"amount": 500})
        fake = fake_bot(self.tmp.name, free=free)
        i = ia()
        with patch.object(B, "pay_steps", return_value="手順"), patch.object(B, "PayView", return_value=None):
            asyncio.run(fake.promo_apply(i, "paid", *GOOD))
        body = calls["/api/promo/order"]
        self.assertEqual(body["price"], promo.PRICE_DEFAULT)
        pid = body["ref"]
        self.assertEqual(fake.promos.get(pid)["state"], "unpaid")
        fake.dm.assert_not_awaited()                                            # 払う前はオーナーに知らせない
        asyncio.run(fake.promo_paid("ORD1", {"product": "promo", "ref": pid}, U1))
        self.assertEqual(fake.promos.get(pid)["state"], "pending")
        self.assertIn("500円", fake.dm.await_args_list[0].args[1])              # オーナーに金額つきで確認を頼む
        n = fake.dm.await_count
        asyncio.run(fake.promo_paid("ORD1", {"product": "promo", "ref": pid}, U1))   # あとからの入金の知らせが重なっても
        self.assertEqual(fake.dm.await_count, n)                                # 二重に知らせない

    def _approved(self, kind):
        ch = MagicMock()
        ch.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/2/3"))
        ch.create_invite = AsyncMock(return_value=SimpleNamespace(url="https://discord" + ".gg/ours"))
        panel_kind = "promo_paid" if kind == "paid" else "promo_mutual"
        fake = fake_bot(self.tmp.name)
        fake.panels = SimpleNamespace(all=lambda: [(10, 1, panel_kind)])
        fake.get_channel = lambda cid: ch if cid == 10 else None
        pid = fake.promos.add(kind, U1, *GOOD, "", "こるあ", "xl10u")
        if kind == "paid":
            fake.promos.take(pid, "unpaid", "pending")
        return fake, ch, pid

    def test_owner_approves_mutual_posts_and_sends_our_ad(self):
        fake, ch, pid = self._approved("mutual")
        i = ia(OWNER)
        asyncio.run(fake.promo_review(i, "ok", pid))
        sent = ch.send.await_args
        self.assertTrue(sent.kwargs["embed"].title.endswith("TEST鯖"))
        self.assertEqual(next(f.value for f in sent.kwargs["embed"].fields if f.name == promo.WHO), "こるあ（@xl10u）")
        self.assertIn(f"<@{U1}>", sent.args[0])                                       # 本文のメンション（通知なし）
        self.assertEqual(sent.kwargs["view"].children[0].url, f"https://discord.com/users/{U1}")
        self.assertEqual(fake.promos.get(pid)["state"], "approved")
        dm = fake.dm.await_args.args
        self.assertEqual(dm[0], U1)
        self.assertIn("お返し", dm[1])
        self.assertIn("/ours", dm[1])                                          # こちらの招待リンク（実行時に作ったもの）
        self.assertEqual(fake.settings.get("promo_invite"), "https://discord" + ".gg/ours")   # 1回作ったら使い回す
        i2 = ia(OWNER)
        asyncio.run(fake.promo_review(i2, "ok", pid))                          # もう一度押しても
        self.assertEqual(ch.send.await_count, 1)                               # 二重に載せない
        self.assertIn("処理済み", i2.followup.send.await_args.args[0])

    def test_owner_rejects_paid_tells_refund(self):
        fake, ch, pid = self._approved("paid")
        asyncio.run(fake.promo_review(ia(OWNER), "ng", pid))
        ch.send.assert_not_awaited()
        self.assertEqual(fake.promos.get(pid)["state"], "rejected")
        self.assertIn("返金", fake.dm.await_args.args[1])

    def test_non_owner_cannot_review(self):
        fake, ch, pid = self._approved("mutual")
        i = ia(U1)
        asyncio.run(fake.promo_review(i, "ok", pid))
        ch.send.assert_not_awaited()
        self.assertEqual(fake.promos.get(pid)["state"], "pending")
        i.response.send_message.assert_awaited()

    def test_install_creates_once_and_reuses(self):
        fake = fake_bot(self.tmp.name)
        made = {"cats": [], "chs": {}}
        guild = SimpleNamespace(categories=[SimpleNamespace(name="━━━ 🎁 そのほかの商品 ━━━", position=3)])

        async def create_category(name, reason=None):
            cat = SimpleNamespace(id=500, name=name, edit=AsyncMock())
            made["cats"].append(cat)
            guild.categories.append(cat)
            return cat

        async def create_text_channel(name, category=None, reason=None):
            ch = SimpleNamespace(id=600 + len(made["chs"]), name=name)
            made["chs"][ch.id] = ch
            return ch
        guild.create_category = create_category
        guild.create_text_channel = create_text_channel
        guild.get_channel = lambda cid: (made["chs"].get(cid) or next((c for c in made["cats"] if c.id == cid), None))
        placed = []

        async def place(ch, kind, ready=None):
            placed.append(kind)
        fake._place = place
        text = asyncio.run(fake.promo_install(guild))
        self.assertIn("新しく作ったもの", text)
        self.assertEqual(len(made["cats"]), 1)
        made["cats"][0].edit.assert_awaited_with(position=4, reason="TN SHOP: 相互宣伝の並び")   # 「そのほかの商品」の次
        self.assertEqual([c.name for c in made["chs"].values()], [n for _k, n in promo.CHANNELS])
        self.assertEqual(placed, list(promo.KINDS))
        text2 = asyncio.run(fake.promo_install(guild))                           # 2回目は作らない（パネルだけ最新に）
        self.assertIn("もうあった", text2)
        self.assertEqual((len(made["cats"]), len(made["chs"])), (1, 3))


class BootOps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _fake(self, path):
        fake = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")), cfg=SimpleNamespace(owners={OWNER}),
                               dm=AsyncMock(return_value=True), notify=AsyncMock(return_value=True),
                               refresh_panels=AsyncMock(return_value=3), BOOT_OPS_FILE=path, BOOT_OPS_MAX=10)
        fake.run_boot_ops = B.FreeBot.run_boot_ops.__get__(fake)
        return fake

    def _write(self, path, items, mode=0o600):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(items, f)
        os.chmod(path, mode)

    def test_runs_safe_ops_once_and_skips_guarded(self):
        from discord_free import opsreg
        path = os.path.join(self.tmp.name, "boot_ops.json")
        self._write(path, [{"op": "refresh_all", "args": {}},                      # 安全な操作 → 実行
                           {"op": "promo_price", "args": {"yen": "700"}},          # VPS では二段構えの操作 → 実行しない
                           {"op": "pp_send", "args": {}},                          # お金 → 実行しない
                           {"op": "nope"}, "形の悪い1件",                           # 無い操作・形の悪いもの → 飛ばして続ける
                           {"op": "refresh_all", "args": ["配列"]}])               # 引数の形が悪くても落ちない
        self.assertEqual(opsreg.REG["pp_send"].kind, "money")
        self.assertTrue(opsreg.REG["promo_price"].auth_for("vps"))
        fake = self._fake(path)
        asyncio.run(fake.run_boot_ops())
        self.assertFalse(os.path.exists(path))                                  # 1回きり（実行の前に消す）
        self.assertEqual(fake.refresh_panels.await_count, 2)                    # 安全な操作は2件とも実行した
        self.assertIsNone(fake.settings.get("promo_price"))                     # 値段は変えていない
        text = fake.dm.await_args.args[1]
        self.assertEqual((text.count("✅"), text.count("⏭")), (2, 4))
        fake.dm.reset_mock()
        asyncio.run(fake.run_boot_ops())                                        # ファイルが無ければ何もしない
        fake.dm.assert_not_awaited()

    def test_refuses_file_others_can_write(self):
        path = os.path.join(self.tmp.name, "boot_ops.json")
        self._write(path, [{"op": "refresh_all", "args": {}}], mode=0o644)      # ほかの人が読める・書ける形
        fake = self._fake(path)
        asyncio.run(fake.run_boot_ops())
        fake.refresh_panels.assert_not_awaited()
        self.assertIn("権限", fake.dm.await_args.args[1])
        self.assertFalse(os.path.exists(path))

    def test_broken_json_is_reported(self):
        path = os.path.join(self.tmp.name, "boot_ops.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{こわれた")
        os.chmod(path, 0o600)
        fake = self._fake(path)
        asyncio.run(fake.run_boot_ops())
        self.assertIn("壊れて", fake.dm.await_args.args[1])                      # 黙って終わらない


class ThroughAppPromo(unittest.TestCase):
    """お店の本体：有料宣伝の注文 → 支払い済み → 完了（result に ref）。値段の範囲外・形のちがう ref は断る。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True),
                  patch.dict(A._hits, {}, clear=True), patch.object(A, "_persist_orders"),
                  patch.object(site_config, "REVIEWS_ENABLED", False),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_order_and_delivery(self):
        r = self.free.shop._call(U1, "post", "/api/promo/order", {"ref": "prABCDEF123456", "price": 500})
        self.assertEqual((r[0], r[1]["amount"]), (200, 500))
        o = A._orders[r[1]["order"]]
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["result"], {"product": "promo", "ref": "prABCDEF123456"})
        self.assertEqual(self.free.shop._call(U1, "post", "/api/promo/order", {"ref": "prABCDEF123456", "price": 10 ** 7})[0], 400)
        self.assertEqual(self.free.shop._call(U1, "post", "/api/promo/order", {"ref": "bad ref", "price": 500})[0], 400)


if __name__ == "__main__":
    unittest.main()
