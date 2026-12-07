"""🥤 自販機（discord_free/vend.py・管理パネル「🥤 自販機」・お店の注文 type=vend）。"""
import asyncio
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
import site_config
from discord_free import admin, core, vend
from discord_free import bot as B
from discord_free import support as S

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class Basics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_item(self):
        self.assertEqual(vend.check_item("ツール", "500", "", True), ("", 500))
        self.assertEqual(vend.check_item("ツール", "1,200円", "https://example.com/x", False), ("", 1200))
        self.assertIn("商品名", vend.check_item("", "500", "", True)[0])
        self.assertIn("数字", vend.check_item("a", "ごひゃく", "", True)[0])
        self.assertIn("円で", vend.check_item("a", "0", "", True)[0])
        self.assertIn("どちらか1つ", vend.check_item("a", "5", "https://x.example/a", True)[0])
        self.assertIn("ファイルを付けるか", vend.check_item("a", "5", "", False)[0])
        self.assertIn("https://", vend.check_item("a", "5", "http://x.example/a", False)[0])
        self.assertEqual(vend.safe_filename("../../etc/passwd"), "passwd")              # 場所を書き換えられない
        self.assertEqual(vend.safe_filename("ソース 一式.zip"), "ソース_一式.zip")

    def test_store_file_link_and_delivery_count(self):
        path = os.path.join(self.tmp.name, "data", "vend.json")
        st = vend.Store(path)
        f = st.add("ツール", 500, "説明", data=b"PK\x03\x04zipdata", filename="tool.zip")
        link = st.add("動画", 300, link="https://example.com/v")
        self.assertEqual((f["kind"], f["size"], link["kind"]), ("file", len(b"PK\x03\x04zipdata"), "link"))
        self.assertEqual(stat.S_IMODE(os.stat(f["file"]).st_mode), 0o600)              # 売り物のファイルは本人だけ
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.tmp.name, "data", "vend")).st_mode), 0o700)
        self.assertEqual(st.read(f), b"PK\x03\x04zipdata")
        self.assertTrue(st.mark_delivered("ORD1", f["id"]))
        self.assertFalse(st.mark_delivered("ORD1", f["id"]))                            # 2回目は数えない
        st.update(f["id"], active=False)
        self.assertEqual([v["id"] for v in st.active()], [link["id"]])                 # 外したものは一覧に出さない
        again = vend.Store(path).get(f["id"])                                          # 再起動しても覚えている
        self.assertEqual((again["sold"], again["active"]), (1, False))
        self.assertEqual(vend.Store(path).read(again), b"PK\x03\x04zipdata")           # 外してもファイルは残す

    def test_texts_and_registration(self):
        self.assertIn("いまは並んでいる商品がありません", vend.panel_text([]))
        t = vend.panel_text([{"name": "ツール", "price": 500, "kind": "file", "size": 2048, "desc": ""}])
        self.assertIn("ツール", t)
        self.assertIn("500円", t)
        e = vend.panel_embed([{"name": "ツール", "price": 500, "kind": "file", "size": 2048, "desc": "1\n2\n\n3\n4"}])
        self.assertEqual(e.fields[0].name, "1️⃣ ツール")                          # 商品ごとに1つの欄
        self.assertIn("500円", e.fields[0].value)
        self.assertEqual(e.fields[0].value.count("> "), vend.DESC_LINES)          # 説明は3行まで・空行は詰める
        self.assertIn("いまは並んでいる商品がありません", vend.panel_embed([]).fields[0].name)
        self.assertIn("vend", core.PANEL_KINDS)
        self.assertIn("vend", B.SETUP_LABELS)
        self.assertLessEqual(len(core.GAMES) + len(B.SETUP_LABELS), 25)
        self.assertIn("admin_vend", core.ADMIN_KINDS)
        self.assertEqual([c.custom_id for c in admin.VendAdminView().children],
                         ["free:adm:vend:add", "free:adm:vend:list", "free:adm:vend:price", "free:adm:vend:del"])
        for k in ("vend_add", "vend_list", "vend_price", "vend_del"):
            self.assertIn(k, admin.ACTIONS)

        async def build():
            m = vend.AddModal()
            return [c["type"] for c in m.to_dict()["components"]]
        self.assertEqual(asyncio.run(build())[-1], 18)                                 # 最後はファイル欄（Label＋FileUpload）


def ia(uid=U1):
    return SimpleNamespace(user=SimpleNamespace(id=uid, display_name="ひな", name="hina"), message=None,
                           response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock(),
                                                    is_done=lambda: True),
                           followup=SimpleNamespace(send=AsyncMock()))


def fake_bot(tmp, **kw):
    fake = SimpleNamespace(vend=vend.Store(os.path.join(tmp, "v.json")), cfg=SimpleNamespace(owners={OWNER}),
                           settings=S.Settings(os.path.join(tmp, "s.json")), is_blocked=lambda u: False,
                           refresh_panels=AsyncMock(return_value=1), notify=AsyncMock(), dm=AsyncMock(return_value=True),
                           dm_file=AsyncMock(return_value=True), x_shop_post=AsyncMock(), x_invite_url=lambda: "", **kw)
    for name in ("vend_add", "vend_set_price", "vend_remove", "vend_buy", "vend_pick", "vend_deliver", "vend_again", "_reply", "optional_review_view"):
        setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
    return fake


class Admin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_file_owner_only_and_size_limit(self):
        fake = fake_bot(self.tmp.name)
        att = SimpleNamespace(size=20, filename="tool.zip", read=AsyncMock(return_value=b"x" * 20))
        not_owner = ia(U1)
        asyncio.run(fake.vend_add(not_owner, "ツール", "500", "", "", att))
        not_owner.response.send_message.assert_awaited()                              # 管理者以外は入れられない
        self.assertEqual(fake.vend.all(), [])
        big = SimpleNamespace(size=vend.FILE_MAX + 1, filename="big.zip", read=AsyncMock())
        i = ia(OWNER)
        asyncio.run(fake.vend_add(i, "大きい", "500", "", "", big))
        self.assertIn("大きすぎ", i.followup.send.await_args.args[0])
        big.read.assert_not_awaited()
        i = ia(OWNER)
        asyncio.run(fake.vend_add(i, "ツール", "500", "説明", "", att))
        self.assertIn("並べました", i.followup.send.await_args.args[0])
        item = fake.vend.active()[0]
        self.assertEqual((item["name"], item["price"], item["filename"]), ("ツール", 500, "tool.zip"))
        self.assertEqual(fake.refresh_panels.await_args.args[0], {"vend", "admin_vend"})   # パネルにすぐ出す

    def test_price_and_remove(self):
        fake = fake_bot(self.tmp.name)
        item = fake.vend.add("動画", 300, link="https://example.com/v")
        asyncio.run(fake.vend_set_price(ia(OWNER), item["id"], "800"))
        self.assertEqual(fake.vend.get(item["id"])["price"], 800)
        bad = ia(OWNER)
        asyncio.run(fake.vend_set_price(bad, item["id"], "0"))
        self.assertIn("1〜", bad.response.send_message.await_args.args[0])
        asyncio.run(fake.vend_remove(ia(OWNER), item["id"]))
        self.assertEqual(fake.vend.active(), [])


class Buy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")   # 受け渡しで感想の控えを書く
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def _free(self, admin_free=False, calls=None):
        def _call(uid, method, path, body=None):
            if calls is not None:
                calls[path] = body
            return 200, {"order": "ORDvend1", "amount": 0 if admin_free else 500, "admin_free": admin_free}, None
        return SimpleNamespace(unlimited=lambda u: u == OWNER, pay_ready=lambda: True, remember=lambda u: None,
                               shop=SimpleNamespace(_call=_call),
                               retry=lambda u, o: ("done", "", "", {"result": {"product": "vend", "ref": "x"}}))

    def test_customer_gets_payview_owner_gets_free(self):
        calls = {}
        fake = fake_bot(self.tmp.name, free=self._free(False, calls))
        item = fake.vend.add("ツール", 500, data=b"abc", filename="t.zip")
        with patch.object(B, "pay_steps", return_value="手順"), patch.object(B, "PayView", return_value="PV"):
            i = ia(U1)
            asyncio.run(fake.vend_pick(i, item["id"]))
        body = calls["/api/vend/order"]
        self.assertEqual((body["ref"], body["price"], body["admin_free"]), (item["id"], 500, False))
        self.assertEqual(i.followup.send.await_args.kwargs["view"], "PV")
        fake2 = fake_bot(self.tmp.name, free=self._free(True))
        item2 = fake2.vend.add("ツール", 500, data=b"abc", filename="t.zip")
        with patch.object(B, "after_pay", new=AsyncMock()) as ap:
            asyncio.run(fake2.vend_pick(ia(OWNER), item2["id"]))
        ap.assert_awaited_once()                                                      # 管理者はタダ → そのままお渡しへ

    def test_removed_item_cannot_be_bought(self):
        fake = fake_bot(self.tmp.name, free=self._free())
        item = fake.vend.add("ツール", 500, data=b"abc", filename="t.zip")
        fake.vend.update(item["id"], active=False)
        i = ia()
        asyncio.run(fake.vend_pick(i, item["id"]))
        self.assertIn("もう並んでいません", i.followup.send.await_args.args[0])

    def test_deliver_file_once_to_dm_and_again_only_for_buyer(self):
        fake = fake_bot(self.tmp.name)
        item = fake.vend.add("ツール", 500, data=b"SOURCE", filename="tool.zip")
        i = ia(U1)
        asyncio.run(fake.vend_deliver("ORDvend1", {"product": "vend", "ref": item["id"]}, U1, i))
        sent = i.followup.send.await_args
        self.assertEqual(sent.kwargs["file"].filename, "tool.zip")                    # その場で本人にだけ
        self.assertEqual(fake.dm_file.await_args.args[0], U1)                         # DM にも
        view = fake.dm_file.await_args.args[3]
        self.assertEqual(view.children[0].custom_id, "vd:get:ORDvend1")              # 📦 もう一度受け取る
        asyncio.run(fake.vend_deliver("ORDvend1", {"product": "vend", "ref": item["id"]}, U1, None))   # あとからの知らせが重なっても
        self.assertEqual(fake.dm_file.await_count, 1)                                  # DM は1回だけ
        self.assertEqual(fake.vend.get(item["id"])["sold"], 1)
        order = {"product": "vend", "state": "done", "user": U1, "result": {"ref": item["id"]}}
        fake.free = SimpleNamespace(order=lambda oid: order)
        mine = ia(U1)
        asyncio.run(fake.vend_again(mine, "ORDvend1"))
        self.assertEqual(mine.followup.send.await_args.kwargs["file"].filename, "tool.zip")
        other = ia(U2)
        asyncio.run(fake.vend_again(other, "ORDvend1"))                               # 他人のボタンでは受け取れない
        self.assertNotIn("file", other.followup.send.await_args.kwargs)
        self.assertIn("買った本人", other.followup.send.await_args.args[0])

    def test_link_item_delivers_link(self):
        fake = fake_bot(self.tmp.name)
        item = fake.vend.add("動画", 300, link="https://example.com/v")
        i = ia()
        asyncio.run(fake.vend_deliver("ORDvend2", {"product": "vend", "ref": item["id"]}, U1, i))
        self.assertIn("https://example.com/v", i.followup.send.await_args.args[0])
        self.assertNotIn("file", i.followup.send.await_args.kwargs)


class ThroughAppVend(unittest.TestCase):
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

    def test_order_delivery_and_admin_free(self):
        r = self.free.shop._call(U1, "post", "/api/vend/order", {"ref": "vdABCDEF12", "name": "ツール", "price": 500})
        self.assertEqual((r[0], r[1]["amount"]), (200, 500))
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["summary"], "自販機（ツール）")
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["result"], {"product": "vend", "ref": "vdABCDEF12"})
        r2 = self.free.shop._call(OWNER, "post", "/api/vend/order", {"ref": "vdABCDEF12", "name": "ツール", "price": 500, "admin_free": True})
        self.assertEqual((r2[1]["amount"], r2[1].get("admin_free")), (0, True))
        for bad in ({"ref": "bad", "price": 500}, {"ref": "vdABCDEF12", "price": 0}, {"ref": "vdABCDEF12", "price": vend.PRICE_MAX + 1}):
            self.assertEqual(self.free.shop._call(U1, "post", "/api/vend/order", bad)[0], 400)


if __name__ == "__main__":
    unittest.main()
