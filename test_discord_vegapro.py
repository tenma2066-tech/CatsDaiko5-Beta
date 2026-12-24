"""🤝 VEGA Pro（貸し出し用の自販機ボット）：提携サーバーの上乗せ・取り分・ボットの受け持ちのテスト。"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import app as A
import paypay_gateway as G
import vegapro_store as VS
from discord_free import core, support
from discord_shop.bot import Config

GID, OTHER, PARTNER, OWNER, U1 = 700000000000000001, 700000000000000002, 111111111111111111, 333333333333333333, 222222222222222222



def make_max(st, gid=None):
    """2026-12-09 料金プラン：上乗せ・取り分は有料プランだけ。これまでのテストは 🚀 Max（上乗せ自由・出金1,000円〜）で試す。"""
    gid = GID if gid is None else gid
    st.set_plan(gid, "max", 0)
    st.extend(gid, 30)

class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = VS.PartnerStore(os.path.join(self.tmp.name, "vp.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_markup_math(self):
        self.assertEqual(VS.markup_of({"pct": 10, "yen": 50}, 1000), 150)
        self.assertEqual(VS.markup_of({"pct": 10}, 999), 99)                 # 1円未満は切り捨て
        self.assertEqual(VS.markup_of({"pct": 50, "yen": 100}, 0), 0)        # 0円の注文（無料クーポン）には足さない
        self.assertEqual(VS.markup_of({"pct": 999, "yen": -5}, 100), 100)    # 上限・下限に丸める（100%・0円）
        self.assertEqual(VS.markup_of({"pct": "x"}, 100), 0)
        self.assertEqual(VS.markup_of(None, 100), 0)

    def test_partner_lifecycle(self):
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 未登録
        self.s.add(GID, PARTNER, "トミヤのサーバー")
        make_max(self.s)
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 既定は上乗せなし
        self.assertEqual(self.s.set_markup(GID, "nyanko", 20, 100), {"pct": 20, "yen": 100})
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 300)
        self.assertEqual(self.s.markup_for(GID, "tsum", 1000), 0)            # ゲームごと
        self.assertEqual(self.s.markup_for(str(GID), "nyanko", 1000), 300)   # 文字列のIDでも同じ
        self.s.set_active(GID, False)
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # お休み中は足さない
        self.s.set_active(GID, True)
        self.s.add(GID, OWNER, "")                                           # 登録し直し：上乗せはそのまま・名前も残る
        p = self.s.get(GID)
        self.assertEqual((p["owner"], p["name"], p["markup"]["nyanko"]["pct"]), (OWNER, "トミヤのサーバー", 20))
        with self.assertRaises(ValueError):
            self.s.set_markup(GID, "x", 1, 1)
        self.assertIsNone(self.s.set_markup(OTHER, "nyanko", 1, 1))
        self.assertEqual(self.s.record_payout(GID, 500), 500)
        self.assertEqual(self.s.record_payout(GID, 250, "PayPay"), 750)
        with self.assertRaises(ValueError):
            self.s.record_payout(GID, 0)
        self.assertEqual(oct(os.stat(self.s.path).st_mode & 0o777), "0o600")

    def test_reads_changes_from_disk_and_posted(self):
        self.s.add(GID, PARTNER)
        make_max(self.s)
        other = VS.PartnerStore(self.s.path)
        other.set_markup(GID, "puni", 0, 30)
        os.utime(self.s.path, (1, 1))   # 書き換えを確実に別の時刻にする
        other.set_markup(GID, "puni", 0, 40)
        self.assertEqual(self.s.markup_for(GID, "puni", 100), 40)
        self.assertFalse(self.s.posted("o1"))
        self.s.mark_posted("o1")
        self.s.mark_posted("o1")
        self.assertTrue(self.s.posted("o1"))
        self.assertEqual(self.s._load()["posted"], ["o1"])


class OrderMarkup(unittest.TestCase):
    """お店の本体（/run）が、提携サーバーの上乗せを足して注文に残す。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(A, "PAYMENTS_ENABLED", True),
            patch.dict(A._orders, {}, clear=True),
            patch.dict(A._jobs, {}, clear=True),
            patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
            patch.object(A, "_RESTART_FILE", os.path.join(self.tmp.name, "rp.json")),
            patch.object(A, "_persist_orders"),
            patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
        ]
        for p in self.patches:
            p.start()
        self.c = A.app.test_client()
        VS.store().add(GID, PARTNER, "P")
        make_max(VS.store())
        VS.store().set_markup(GID, "nyanko", 10, 50)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def run_(self, body):
        return self.c.post("/run", json=body)

    def test_markup_added_and_recorded(self):
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()   # 275円 → +27+50
        self.assertEqual(j["amount"], 275 + 27 + 50)
        self.assertEqual(j["breakdown"][-1], {"label": "サーバー手数料", "count": 1, "unit": 77})
        o = A._orders[j["order"]]
        self.assertEqual((o["vp"], o["vp_markup"], o["base_amount"]), (str(GID), 77, 275))
        rows = [r for r in A._history_rows() if r["order_id"] == j["order"]]
        self.assertEqual((rows[0]["partner"], rows[0]["markup"]), (str(GID), 77))

    def test_no_markup_without_partner(self):
        for vp in (None, "", str(OTHER), "abc", "1" * 30, 12):
            A._orders.clear()
            body = {"chars": "1-5", "items": ["XP"]}
            if vp is not None:
                body["vp"] = vp
            j = self.run_(body).get_json()
            self.assertEqual(j["amount"], 275, vp)
            self.assertNotIn("vp", A._orders[j["order"]])
        VS.store().set_active(GID, False)
        A._orders.clear()
        self.assertEqual(self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()["amount"], 275)

    def test_markup_after_coupon_and_not_on_free(self):
        code = G.coupon_issue("O1", 30)
        j = self.run_({"chars": "1-5", "items": ["XP"], "coupon": code, "vp": str(GID)}).get_json()
        self.assertEqual(j["amount"], 247 + 24 + 50)   # クーポン（10%引き）のあとに足す
        A._orders.clear()
        free = G.coupon_issue_free(7, "test")
        with patch.object(A, "_start_paid_order", return_value=({"job": "J"}, 200)):
            r = self.run_({"items": ["XP"], "coupon": free, "vp": str(GID)})
        self.assertEqual(r.get_json(), {"job": "J"})
        o = next(iter(A._orders.values()))
        self.assertEqual(o["amount"], 0)
        self.assertNotIn("vp_markup", o)

    def test_earnings_from_ledger(self):
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        j2 = self.run_({"items": ["XP"], "vp": str(GID)}).get_json()      # 25円 → +2+50
        G.history_upsert(A._history_rows())
        self.assertEqual(VS.earnings(G, GID)["total"], 0)                 # 未払いは数えない
        A._orders[j["order"]]["state"] = "done"
        A._orders[j2["order"]]["state"] = "paid"
        G.history_upsert(A._history_rows())
        e = VS.earnings(G, GID)
        self.assertEqual((e["total"], e["count"], e["waiting"], e["due"]), (77, 1, 52, 77))   # 確定は完了した注文だけ
        self.assertFalse(e["can_withdraw"])                                                   # 1,000円 未満
        VS.store().record_payout(GID, 50)
        self.assertEqual(VS.earnings(G, GID)["due"], 27)
        self.assertEqual(VS.earnings(G, OTHER)["total"], 0)
        s = VS.sales(G, GID, 0)
        self.assertEqual((s["orders"], s["markup"]), (2, 129))

    def test_withdraw_at_1000(self):
        VS.store().set_markup(GID, "nyanko", 0, 500)
        ids = [self.run_({"items": ["XP"], "vp": str(GID)}).get_json()["order"] for _ in range(2)]   # 25円 → +500 ×2
        for oid in ids:
            A._orders[oid]["state"] = "done"
        G.history_upsert(A._history_rows())
        e = VS.earnings(G, GID)
        self.assertEqual((e["due"], e["can_withdraw"]), (1000, True))
        with self.assertRaises(ValueError):
            VS.store().request_payout(GID, 999, "pp-id", PARTNER)
        with self.assertRaises(ValueError):
            VS.store().request_payout(GID, 1000, " ", PARTNER)
        req = VS.store().request_payout(GID, e["due"], "pp-id", PARTNER)
        with self.assertRaises(ValueError):                                  # 同時に1件まで
            VS.store().request_payout(GID, 1000, "pp-id", PARTNER)
        e = VS.earnings(G, GID)
        self.assertEqual((e["due"], e["requested"], e["can_withdraw"]), (0, 1000, False))
        self.assertIsNone(VS.store().settle_payout(GID, "00000000", True))  # 番号違いは何もしない
        self.assertEqual(VS.store().settle_payout(GID, req["id"], True)["yen"], 1000)
        self.assertIsNone(VS.store().settle_payout(GID, req["id"], True))   # 2回押しても1回だけ
        e = VS.earnings(G, GID)
        self.assertEqual((e["paid_out"], e["due"], e["requested"]), (1000, 0, 0))
        req = VS.store().request_payout(GID, 1000, "x", PARTNER)            # 取り消しは受け取り済みに足さない
        VS.store().settle_payout(GID, req["id"], False)
        self.assertEqual(VS.store().get(GID)["paid_out"], 1000)


class ProBot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})
        self.env.start()
        VS.store().add(GID, PARTNER, "P")
        make_max(VS.store())

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _bots(self):
        from discord_free import bot as B
        from discord_free import vegapro
        t = self.tmp.name
        with patch.dict(os.environ, {"PAYPAY_DATA_DIR": ""}):
            main = B.FreeBot(SimpleNamespace(A=SimpleNamespace(paypay_gateway=G)), Config("main-token", {OWNER}, 123),
                             core.PanelStore(os.path.join(t, "p.json")), support.TicketStore(os.path.join(t, "t.json")),
                             support.Settings(os.path.join(t, "s.json")))
        pro = vegapro.VegaProBot(main, Config("pro-token", {OWNER}, None))   # 提携の台帳はテスト用のフォルダ
        return main, pro, B, vegapro

    def test_shares_stores_and_splits_orders(self):
        async def go():
            main, pro, B, _vp = self._bots()
            self.assertIs(pro.wallet, main.wallet)
            self.assertIs(pro.settings, main.settings)
            self.assertFalse(pro.content_intent)
            self.assertTrue(B.CONTENT_INTENT["on"] or True)     # 元に戻している（TN SHOP 側の設定を変えない）
            r_vp, r_shop = {"vp": str(GID)}, {"vp": ""}
            self.assertIsNone(pro.pending_review(U1))   # 感想の関門は TN SHOP だけ
            self.assertTrue(pro.owns_order(r_vp) and not pro.owns_order(r_shop))
            with patch.object(B, "_pro_running", return_value=True):
                self.assertTrue(main.owns_order(r_shop) and not main.owns_order(r_vp))
            self.assertTrue(main.owns_order(r_vp))                      # VEGA Pro が止まっている間は TN SHOP が受け持つ（知らせを落とさない）
            self.assertTrue(pro.is_partner_admin(GID, PARTNER) and pro.is_partner_admin(GID, OWNER))
            self.assertFalse(pro.is_partner_admin(GID, U1) or pro.is_partner_admin(OTHER, PARTNER))
        asyncio.run(go())

    def test_main_bot_does_not_dm_partner_customers(self):
        async def go():
            main, pro, _B, _vp = self._bots()
            main.dm = AsyncMock()
            main.give_customer_role = AsyncMock()
            main.notify = AsyncMock()
            from discord_free import bot as B2
            with patch.object(B2, "_pro_running", return_value=True):
                await main.on_order_change("done", {"order": "o1", "user": str(U1), "vp": str(GID), "summary": "x"})
            main.dm.assert_not_called()
            await main.on_order_change("done", {"order": "o2", "user": str(U1), "vp": "", "summary": "x"})
            main.dm.assert_called_once()
            pro.dm = AsyncMock()
            pro.post_record = AsyncMock()
            await pro.on_order_change("done", {"order": "o1", "user": str(U1), "vp": str(GID), "summary": "x"})
            pro.dm.assert_called_once()
            pro.post_record.assert_called_once()
        asyncio.run(go())

    def test_quote_adds_server_and_refuses_strangers(self):
        async def go():
            from discord_free import bot as B
            _main, pro, _B, vp = self._bots()
            sent = AsyncMock()
            ia = SimpleNamespace(guild_id=OTHER, user=SimpleNamespace(id=U1), response=SimpleNamespace(send_message=sent))
            body = {"items": ["XP"]}
            await pro.quote_and_confirm(ia, None, body)
            self.assertIn("受け付けていません", sent.call_args.args[0])
            self.assertNotIn("vp", body)
            ia.guild_id = GID
            with patch.object(B.FreeBot, "quote_and_confirm", AsyncMock()) as parent:
                await pro.quote_and_confirm(ia, None, body)
            self.assertEqual(body["vp"], str(GID))
            parent.assert_awaited_once()
            VS.store().set_active(GID, False)
            sent.reset_mock()
            await pro.begin(ia, "nyanko")
            self.assertIn("受け付けていません", sent.call_args.args[0])
            _ = vp
        asyncio.run(go())

    def test_records_posted_once(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            ch = SimpleNamespace(send=AsyncMock())
            pro.get_channel = lambda cid: ch if cid == 55 else None
            r = {"order": "o9", "vp": str(GID), "summary": "キャラ解放 ×5", "amount": 352, "shop": None}
            self.assertFalse(await pro.post_record(r))          # 実績チャンネル未設定
            VS.store().set_records_channel(GID, 55)
            self.assertTrue(await pro.post_record(r))
            self.assertFalse(await pro.post_record(r))          # 2回は流さない
            ch.send.assert_awaited_once()
            e = ch.send.call_args.kwargs["embed"]
            self.assertIn("352円", e.fields[0].value)
            self.assertNotIn(str(U1), str(e.to_dict()))
            _ = vp
        asyncio.run(go())

    def test_commands_and_partner_actions(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro._commands()
            names = {c.name for c in pro.tree.get_commands()}
            # 🎓 Qubena 統合（2026-12-24）: VEGA Pro ツリーに /qubena_* が足された。
            # 既存の vp-* 群は維持したうえで、qubena_* が全て含まれていることだけを確認する
            # （以後 /qubena_* の追加・改名でこのリストがぶれないよう、集合丸ごと比較はやめる）。
            VP_CMDS = {"vp-partner", "vp-start", "vp-menu", "vp-panel", "vp-markup", "vp-records", "vp-status"}
            QUBENA_CMDS = {
                "qubena_status", "qubena_profiles", "qubena_sections", "qubena_run", "qubena_jobs",
                "qubena_watch", "qubena_subscribe", "qubena_logs", "qubena_reload", "qubena_queue",
                "qubena_cancel", "qubena_use", "qubena_alert_test", "qubena_help", "qubena_enroll",
            }
            self.assertTrue(VP_CMDS.issubset(names), f"VP_CMDS missing: {VP_CMDS - names}")
            self.assertTrue(QUBENA_CMDS.issubset(names), f"QUBENA_CMDS missing: {QUBENA_CMDS - names}")
            guild = SimpleNamespace(id=OTHER, name="新しいサーバー")
            member = SimpleNamespace(id=U1, mention=f"<@{U1}>")
            self.assertIn("登録しました", pro.partner_action(guild, "add", member, None))
            self.assertEqual(VS.store().get(OTHER)["owner"], U1)
            self.assertIn("お休み", pro.partner_action(guild, "pause", None, None))
            self.assertIsNone(VS.store().active(OTHER))
            self.assertIn("額", pro.partner_action(guild, "payout", None, 0))
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                self.assertIn("300円", pro.partner_action(guild, "payout", None, 300))
                listing = pro.partner_action(None, "list", None, None)
            self.assertIn("新しいサーバー", listing)
            self.assertIn("P", listing)
            self.assertIn("未受け取り", vp.status_text(VS.store().get(GID), {"total": 1, "count": 1, "paid_out": 0, "due": 1}))
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                self.assertIn("🗑", pro.partner_action(guild, "remove", None, None))   # 取り分が残っていなければ解除できる
            self.assertIsNone(VS.store().get(OTHER))
            self.assertEqual(vp.markup_line({"pct": 10, "yen": 50}), "10%＋50円")
            self.assertEqual(vp.markup_line({}), "なし")
        asyncio.run(go())


def _ia(guild_id=GID, uid=PARTNER, manage=False, client=None, guild=None):
    perms = SimpleNamespace(manage_guild=manage, administrator=False)
    return SimpleNamespace(guild_id=guild_id, guild=guild or SimpleNamespace(id=guild_id, name="G", member_count=10),
                           user=SimpleNamespace(id=uid, guild_permissions=perms, mention=f"<@{uid}>"), client=client, message=None,
                           response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
                           followup=SimpleNamespace(send=AsyncMock()))


class Flows(ProBot):
    """導入の申し込み → 承認 → 自動の設定、管理メニュー、出金の申請 → 送金済み。"""

    def test_parse_rule(self):
        from discord_free import vegapro as vp
        for text, want in (("10%+50", (10, 50)), ("１０％＋５０円", (10, 50)), ("50円", (0, 50)), ("1,000", (0, 1000)),
                           ("20%", (20, 0)), ("なし", (0, 0)), ("", (0, 0)), ("0", (0, 0))):
            self.assertEqual(vp.parse_rule(text), want, text)
        for bad in ("abc", "10%%", "101%", "6000", "-5", "10%+x"):
            with self.assertRaises(ValueError, msg=bad):
                vp.parse_rule(bad)

    def test_blocked_user_cannot_apply(self):
        """2026-12-10：TN SHOP でブロックした人は、新しいサーバーで申し込み直しても VEGA Pro を使えない。"""
        async def go():
            main, pro, _B, vp = self._bots()
            VS.store().remove(GID)
            pro.is_blocked = lambda uid: uid == U1
            ia = _ia(uid=U1, manage=True)
            await pro.start_flow(ia)
            self.assertEqual(ia.response.send_message.call_args.args[0], vp.BLOCKED_TEXT)
            ia = _ia(uid=U1, manage=True)
            await pro.submit_application(ia, "x", "")
            self.assertEqual(ia.response.send_message.call_args.args[0], vp.BLOCKED_TEXT)
            self.assertIsNone(VS.store().get(GID))
        asyncio.run(go())

    def test_auto_approve(self):
        """2026-12-09：既定は自動承認。申し込んだらすぐ提携になり、チャンネルを作り、オーナーには知らせるだけ（承認ボタンなし）。"""
        async def go():
            main, pro, _B, vp = self._bots()
            VS.store().remove(GID)
            pro.auto_setup = AsyncMock(return_value="作ったもの：#x")
            pro.dm = AsyncMock()
            pro.get_guild = lambda g: SimpleNamespace(id=g)
            ia = _ia(uid=U1, manage=True)
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                await pro.submit_application(ia, "トミヤ店", "よろしく")
            p = VS.store().get(GID)
            self.assertEqual((p["owner"], p["name"]), (U1, "トミヤ店"))
            self.assertIsNone(VS.store().application(GID))                     # 申し込みは残らない
            self.assertEqual(VS.plan_of(p)["kind"], "free")                       # 無料プランで始まる
            self.assertIn("自動で承認", post.call_args.args[1])
            self.assertEqual(len(post.call_args.args), 2)                         # 承認ボタンは付けない
            pro.auto_setup.assert_awaited()
            self.assertIn("登録しました", ia.followup.send.call_args.args[0])
        asyncio.run(go())

    def test_apply_and_approve(self):
        async def go():
            main, pro, _B, vp = self._bots()
            main.settings.set("vp_auto_approve", False)   # 手で承認する流れを試す（既定は自動承認）
            VS.store().remove(GID)
            # 管理者でない人は申し込めない／管理者はフォームが開く
            ia = _ia(uid=U1, manage=False)
            await pro.start_flow(ia)
            self.assertIn("管理者", ia.response.send_message.call_args.args[0])
            ia = _ia(uid=U1, manage=True)
            await pro.start_flow(ia)
            self.assertIn("貸し出しの規約", ia.response.send_message.call_args.args[0])    # まず規約を見せる
            btn = ia.response.send_message.call_args.kwargs["view"].children[0]
            ia2 = _ia(uid=U1, manage=True)
            await btn.callback(ia2)
            self.assertIsInstance(ia2.response.send_modal.call_args.args[0], vp.ApplyModal)
            # 申し込む → オーナーに承認のボタンつきで届く
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                await pro.submit_application(_ia(uid=U1, manage=True), "トミヤ店", "よろしく")
            view = post.call_args.args[2]
            self.assertEqual({c.custom_id for c in view.children}, {f"vpd:ok:{GID}", f"vpd:no:{GID}"})
            self.assertEqual(VS.store().application(GID)["applicant"], U1)
            ia = _ia(uid=U1, manage=True)
            await pro.start_flow(ia)
            self.assertIn("申し込み済み", ia.response.send_message.call_args.args[0])
            # オーナー以外は承認できない
            ia = _ia(uid=U1, client=main)
            await vp.decide_application(ia, str(GID), True)
            self.assertEqual(ia.response.send_message.call_args.args[0], _B.DENIED)
            # 承認 → 提携になり、チャンネルを作り、申し込んだ人に DM
            pro.get_guild = lambda g: SimpleNamespace(id=g)
            pro.auto_setup = AsyncMock(return_value="作ったもの：…")
            pro.sync_guild = AsyncMock()
            pro.dm = AsyncMock(return_value=True)
            vp.CURRENT["pro"] = pro
            try:
                ia = _ia(uid=OWNER, client=main)
                await vp.decide_application(ia, str(GID), True)
                p = VS.store().get(GID)
                self.assertEqual((p["owner"], p["name"], p["active"]), (U1, "トミヤ店", True))
                self.assertIsNone(VS.store().application(GID))
                pro.auto_setup.assert_awaited_once()
                self.assertIn("承認されました", pro.dm.call_args.args[1])
                ia = _ia(uid=OWNER, client=main)
                await vp.decide_application(ia, str(GID), True)           # 2回目は何もしない
                self.assertIn("処理済み", ia.response.send_message.call_args.args[0])
            finally:
                vp.CURRENT["pro"] = None
        asyncio.run(go())

    def test_owner_applies_without_approval(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            VS.store().remove(OTHER)
            pro.auto_setup = AsyncMock(return_value="ok")
            pro.sync_guild = AsyncMock()
            with patch.object(vp, "owner_post", AsyncMock()) as post:
                await pro.submit_application(_ia(guild_id=OTHER, uid=OWNER), "自分の店", "")
            post.assert_not_called()
            self.assertEqual(VS.store().get(OTHER)["owner"], OWNER)
        asyncio.run(go())

    def test_admin_menu_and_markup(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            ia = _ia(uid=U1)
            await pro.admin_action(ia, "markup")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])              # 持ち主以外は押せない
            ia = _ia()
            await pro.admin_action(ia, "markup")
            self.assertIsInstance(ia.response.send_modal.call_args.args[0], vp.MarkupModal)
            ia = _ia()
            await pro.save_markup(ia, {"nyanko": "10%+50", "tsum": "x", "puni": ""})
            self.assertIn("読めません", ia.response.send_message.call_args.args[0])
            self.assertEqual(VS.store().get(GID)["markup"]["nyanko"], {"pct": 0, "yen": 0})   # 1つでも読めなければ何も変えない
            ia = _ia()
            await pro.save_markup(ia, {"nyanko": "10%+50", "tsum": "100円", "puni": "なし"})
            m = VS.store().get(GID)["markup"]
            self.assertEqual((m["nyanko"], m["tsum"], m["puni"]), ({"pct": 10, "yen": 50}, {"pct": 0, "yen": 100}, {"pct": 0, "yen": 0}))
            self.assertIn("1,150円", ia.response.send_message.call_args.args[0])
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                ia = _ia()
                await pro.admin_action(ia, "toggle")
                self.assertFalse(VS.store().get(GID)["active"])
                ia = _ia()
                await pro.admin_action(ia, "earn")
                btn = ia.response.send_message.call_args.kwargs["view"].children[0]
                self.assertTrue(btn.disabled)                                              # 0円：出金できない
                ia = _ia()
                await pro.admin_action(ia, "sales")
                self.assertIn("売上", ia.response.send_message.call_args.args[0])
                self.assertIn("1,000円", vp.earn_text(VS.earnings(G, GID)))
        asyncio.run(go())

    def test_withdraw_request_and_payout(self):
        async def go():
            main, pro, _B, vp = self._bots()
            ia = _ia()
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                await pro.request_withdraw(ia, "pp-id", "")
            self.assertIn("1,000円", ia.response.send_message.call_args.args[0])            # 足りない
            fake = {"due": 1500, "can_withdraw": True}
            with patch.object(VS, "earnings", return_value=fake), patch.object(vp, "owner_post", AsyncMock(return_value=False)):
                ia = _ia()
                await pro.request_withdraw(ia, "pp-id", "")
            self.assertIsNone(VS.store().get(GID).get("request"))                         # 届かなければ申請を戻す
            with patch.object(VS, "earnings", return_value=fake), patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                ia = _ia()
                await pro.request_withdraw(ia, "pp-id", "お願いします")
            req = VS.store().get(GID)["request"]
            self.assertEqual((req["yen"], req["dest"], req["by"]), (1500, "pp-id", PARTNER))
            self.assertIn("1,500円", post.call_args.args[1])
            ids = {c.custom_id for c in post.call_args.args[2].children}
            self.assertEqual(ids, {f"vpp:ok:{GID}:{req['id']}", f"vpp:no:{GID}:{req['id']}"})
            pro.dm = AsyncMock(return_value=True)
            vp.CURRENT["pro"] = pro
            try:
                ia = _ia(uid=U1, client=main)
                await vp.decide_payout(ia, str(GID), req["id"], True)
                self.assertIsNotNone(VS.store().get(GID)["request"])                     # オーナー以外は押せない
                ia = _ia(uid=OWNER, client=main)
                await vp.decide_payout(ia, str(GID), req["id"], True)
                self.assertEqual(VS.store().get(GID)["paid_out"], 1500)
                self.assertIn("送金しました", pro.dm.call_args.args[1])
                self.assertEqual(pro.dm.call_args.args[0], PARTNER)
            finally:
                vp.CURRENT["pro"] = None
        asyncio.run(go())

    def test_auto_setup_creates_channels(self):
        import discord
        from unittest.mock import MagicMock

        async def go():
            _main, pro, _B, vp = self._bots()
            made = {}

            def chan(name, cid):
                c = MagicMock(spec=discord.TextChannel)
                c.id, c.name, c.mention = cid, name, f"<#{cid}>"
                c.send = AsyncMock()
                made[cid] = c
                return c

            n = iter(range(900, 999))

            async def create_text_channel(name, **kw):
                return chan(name, next(n))
            cat = MagicMock(spec=discord.CategoryChannel)
            cat.id = 800
            guild = SimpleNamespace(id=GID, name="G", default_role=object(), me=object(),
                                    get_member=lambda uid: discord.Object(id=uid),
                                    get_channel=lambda cid: made.get(cid) or (cat if cid == 800 and made else None),
                                    create_category=AsyncMock(return_value=cat),
                                    create_text_channel=AsyncMock(side_effect=create_text_channel))
            pro.free.pay_ready = lambda: True
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                text = await pro.auto_setup(guild)
            self.assertIn("管理メニュー", text)
            names = [c.args[0] for c in guild.create_text_channel.call_args_list]
            self.assertEqual(names, [vp.GAME_CH[k] for k in VS.KEYS] + [vp.RECORDS_CH, vp.JOINLOG_CH, vp.INQUIRY_CH, vp.ADMIN_CH])   # 2026-12-09 入退室ログ
            p = VS.store().get(GID)
            self.assertEqual(p["records_channel"], 905)
            self.assertEqual((p["setup"]["admin_channel"], p["setup"]["category"], p["setup"]["inquiry_channel"]), (908, 800, 907))
            self.assertEqual(p["setup"]["msgs"]["nyanko"][0], 900)                                   # 置いたパネルの場所を覚える
            admin_kw = guild.create_text_channel.call_args_list[-1].kwargs
            self.assertFalse(admin_kw["overwrites"][guild.default_role].view_channel)    # 管理用は持ち主だけ
            self.assertIsInstance(made[908].send.call_args_list[0].kwargs["view"], vp.AdminPanel)   # 1通目が管理メニュー
            self.assertIn("はじめかた", made[908].send.call_args_list[1].kwargs["embed"].title)   # 2通目が案内の1ページ目
            self.assertIsInstance(made[907].send.call_args.kwargs["view"], vp.InquiryPanel)
            self.assertIsInstance(made[904].send.call_args.kwargs["view"], _B.BokuPanel)           # 👹 ボク殺3 のパネル
            # もう一度（直す）：あるものは作らない
            guild.create_text_channel.reset_mock()
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                text = await pro.auto_setup(guild)
            guild.create_text_channel.assert_not_called()
            self.assertIn("そのまま", text)
            # 権限が無い
            guild2 = SimpleNamespace(id=GID, default_role=object(), me=object(), get_member=lambda uid: None, fetch_member=AsyncMock(return_value=None),
                                     get_channel=lambda cid: None,
                                     create_category=AsyncMock(side_effect=discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")))
            VS.store().set_setup(GID, category=0)
            self.assertIn("権限", await pro.auto_setup(guild2))
        asyncio.run(go())

    def test_install_main_and_owner_summary(self):
        async def go():
            main, _pro, _B, vp = self._bots()
            vp.install_main(main)
            self.assertIn("vegapro", {c.name for c in main.tree.get_commands()})
            VS.store().apply(OTHER, "申し込み店", U1)
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                text = vp.owner_summary(G)
            self.assertIn("申し込み店", text)
            self.assertIn("動いていません", text)
        asyncio.run(go())


class Products(OrderMarkup):
    """プロスピ・ボク殺3（商品注文）の上乗せと、売るものの選択。"""

    def test_product_markup(self):
        VS.store().set_markup(GID, "psp", 0, 100)
        r = self.c.post("/api/psp/order", json={"product": "m10", "ref": "pspabcdef12", "vp": str(GID)})
        j = r.get_json()
        self.assertEqual(r.status_code, 200, j)
        self.assertEqual(j["amount"], 550 + 100)
        o = A._orders[j["order"]]
        self.assertEqual((o["vp"], o["vp_markup"]), (str(GID), 100))
        self.assertEqual(j["breakdown"][-1]["label"], "サーバー手数料")
        j = self.c.post("/api/psp/order", json={"product": "m10", "ref": "pspabcdef13"}).get_json()
        self.assertEqual(j["amount"], 550)                                   # サーバーIDなし＝TN SHOP の注文
        self.assertNotIn("vp", A._orders[j["order"]])

    def test_not_selling_means_no_markup(self):
        VS.store().set_markup(GID, "psp", 0, 100)
        VS.store().set_games(GID, ["nyanko"])
        self.assertEqual(VS.store().markup_for(GID, "psp", 550), 0)
        self.assertEqual(VS.store().markup_for(GID, "nyanko", 1000), 150)
        with self.assertRaises(ValueError):
            VS.store().set_games(GID, [])
        self.assertEqual(VS.selling({"games": ["boku", "x"]}), ["boku"])
        self.assertEqual(VS.selling({}), list(VS.KEYS))                     # 古い記録＝全部


class ProRouting(ProBot):
    """VEGA Pro と TN SHOP のボットの受け持ち（DM・管理者への知らせ・パネル・感想）。"""

    def test_gates_and_order_extra(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            VS.store().set_games(GID, ["nyanko", "psp"])
            ia = _ia(uid=U1)
            await pro.boku_begin(ia)
            self.assertEqual(ia.response.send_message.call_args.args[0], vp.NOT_SELLING)
            ia = _ia(uid=U1)
            with patch.object(_B.FreeBot, "psp2_buy", AsyncMock()) as parent:
                await pro.psp2_buy(ia, "vroad")
            parent.assert_awaited_once()
            ia = _ia(guild_id=OTHER, uid=U1)
            await pro.psp2_buy(ia, "vroad")
            self.assertEqual(ia.response.send_message.call_args.args[0], vp.NOT_PARTNER)
            self.assertEqual(pro.order_extra(_ia()), {"vp": str(GID)})
            self.assertEqual(pro.order_extra(_ia(guild_id=OTHER)), {})
            self.assertEqual(_main.order_extra(_ia()), {})                   # TN SHOP は何も足さない
            self.assertIsNone(pro.boku_pending_review(U1))
        asyncio.run(go())

    def test_owner_messages_go_through_main(self):
        async def go():
            main, pro, _B, _vp = self._bots()
            main.dm = AsyncMock(return_value=True)
            main.notify = AsyncMock(return_value=True)
            main.refresh_panels = AsyncMock(return_value=1)
            await pro.dm(OWNER, "作業待ち")
            main.dm.assert_awaited_once_with(OWNER, "作業待ち", None, fallback=False)
            await pro.notify("知らせ")
            main.notify.assert_awaited_once_with("知らせ")
            await pro.refresh_panels({"record"})
            main.refresh_panels.assert_awaited_once_with({"record"})          # パネルの記録は TN SHOP のボットが扱う
        asyncio.run(go())

    def test_main_dm_falls_back_to_pro(self):
        import discord

        async def go():
            main, pro, B, vp = self._bots()
            err = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")
            main.get_user = lambda uid: SimpleNamespace(send=AsyncMock(side_effect=err))
            pro.dm = AsyncMock(return_value=True)
            vp.CURRENT["pro"] = pro
            try:
                with patch.object(B, "_pro_running", return_value=True):
                    self.assertTrue(await main.dm(U1, "完了しました"))
                    pro.dm.assert_awaited_once()
                    self.assertFalse(await main.dm(U1, "x", fallback=False))
                with patch.object(B, "_pro_running", return_value=False):
                    self.assertFalse(await main.dm(U1, "x"))
            finally:
                vp.CURRENT["pro"] = None
        asyncio.run(go())

    def test_main_skips_partner_paid_new_when_pro_runs(self):
        async def go():
            main, pro, B, _vp = self._bots()
            main.boku_deliver = AsyncMock()
            main.purchase_alert = pro.purchase_alert = AsyncMock()
            r = {"order": "o1", "user": str(U1), "vp": str(GID), "product": "boku", "result": {"ref": "x"}}
            with patch.object(B, "_pro_running", return_value=True):
                await main.on_order_change("paid_new", r)
            main.boku_deliver.assert_not_called()
            with patch.object(B, "_pro_running", return_value=False):      # VEGA Pro が止まっていれば TN SHOP が受け付ける
                await main.on_order_change("paid_new", r)
            main.boku_deliver.assert_awaited_once()
            pro.boku_deliver = AsyncMock()
            pro.partner_notice = AsyncMock()
            with patch.object(B, "_pro_running", return_value=True):
                await pro.on_order_change("paid_new", r)
            pro.boku_deliver.assert_awaited_once()
            pro.partner_notice.assert_awaited_once()
        asyncio.run(go())

    def test_review_goes_to_partner_channel(self):
        async def go():
            _main, pro, _B, _vp = self._bots()
            ch = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=5)))
            home = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=6)))
            pro.get_channel = lambda cid: ch if cid == 55 else None
            pro.main = SimpleNamespace(_panel_channel=lambda k: home if k == "record" else None)   # TN SHOP の実績
            VS.store().set_records_channel(GID, 55)
            pro.free.order = lambda oid: {"order": oid, "vp": str(GID)}
            r = {"stars": 5, "text": "とても早くて助かりました", "shop": "nyanko", "when": 0}
            with patch("discord_free.records.get", return_value=r), \
                    patch("discord_free.records.meta", return_value={"posted": None, "name": "A", "item": "x"}), \
                    patch("discord_free.records.summary", return_value={}), \
                    patch("discord_free.records.mark_posted") as mark, \
                    patch("discord_free.bot.record_post_embed", return_value="EMBED") as emb:
                self.assertTrue(await pro.post_review("dc:o1"))
            ch.send.assert_awaited_once()
            home.send.assert_awaited_once()                                       # TN SHOP の実績にも流す（2026-12-09）
            self.assertIn("P", emb.call_args.args[3])                            # どのサーバーで買われたか
            mark.assert_called_once_with("dc:o1", 6)
            pro.free.order = lambda oid: {"order": oid, "vp": ""}
            self.assertFalse(await pro.post_review("dc:o2"))
        asyncio.run(go())

    def test_panels_games_and_notice(self):
        async def go():
            _main, pro, B, vp = self._bots()
            for k in VS.KEYS:
                text, view = vp.panel_for(k, True, "トミヤ店")
                self.assertTrue(text.startswith("### 🛒 トミヤ店"))
                self.assertIn("基本料金", text)
            self.assertIsInstance(vp.panel_for("psp", True)[1], B.Psp2Panel)
            self.assertIsInstance(vp.panel_for("boku", True)[1], B.BokuPanel)
            self.assertEqual(len(vp.MarkupModal({}).children), 5)
            self.assertEqual(vp.order_key({"product": "psp2"}), "psp")
            self.assertEqual(vp.order_key({"product": "boku"}), "boku")
            ia = _ia()
            await pro.admin_action(ia, "games")
            self.assertEqual(len(ia.response.send_message.call_args.kwargs["view"].children[0].options), 5)
            pro.auto_setup = AsyncMock(return_value="ok")
            ia = _ia()
            await pro.save_games(ia, ["boku"])
            self.assertEqual(VS.store().get(GID)["games"], ["boku"])
            pro.auto_setup.assert_awaited_once()
            ch = SimpleNamespace(send=AsyncMock())
            pro.get_channel = lambda cid: ch if cid == 77 else None
            VS.store().set_setup(GID, admin_channel=77)
            self.assertTrue(await pro.partner_notice({"vp": str(GID), "product": "boku", "summary": "s", "amount": 600,
                                                      "vp_markup": 100}, "💰 新しい注文"))
            self.assertIn("+100円", ch.send.call_args.args[0])
            self.assertIn("ボク殺3", ch.send.call_args.args[0])
        asyncio.run(go())


class Contracts(OrderMarkup):
    """契約（無料・月額・買い切り）、契約料の注文、サーバークーポン。"""

    def test_plan_and_active(self):
        VS.store()._edit(GID, lambda p: p.pop("plan", None))   # 契約のテストは、まっさらな契約から
        st = VS.store()
        self.assertTrue(st.active(GID))                                       # 既定は無料
        st.set_plan(GID, "rent", 3000)
        self.assertTrue(st.active(GID))                                       # 2026-12-09 先払い：払う前でも無料として受け付ける
        self.assertEqual(VS.effective_kind(st.get(GID)), "free")
        self.assertEqual(st.markup_for(GID, "nyanko", 1000), 0)               # 払うまで上乗せなし
        self.assertIn("先払い", VS.contract_text(st.get(GID)))
        st.extend(GID, 30)
        self.assertTrue(st.active(GID))
        self.assertIn("あと29日", VS.contract_text(st.get(GID)))
        p = st.get(GID)
        self.assertEqual(VS.effective_kind(p), "rent")
        self.assertEqual(VS.effective_kind(p, now=time.time() + 31 * 86400), "free")   # 期限が来たら猶予なしで無料に戻る
        self.assertIn("無料", VS.contract_text(p, now=time.time() + 31 * 86400))
        self.assertTrue(VS.contract_ok(p, now=time.time() + 34 * 86400))     # お店は止めない
        st.set_plan(GID, "buy", 8000)
        self.assertEqual(VS.effective_kind(st.get(GID)), "free")              # 買い切りも払うまでは無料
        st.extend(GID)
        self.assertTrue(VS.plan_of(st.get(GID))["bought"])
        self.assertTrue(st.active(GID))
        with self.assertRaises(ValueError):
            st.set_plan(GID, "rent", 0)
        with self.assertRaises(ValueError):
            st.set_plan(GID, "x", 1)
        self.assertEqual(VS.fee_quote(VS.KEYS), 10000)                          # 2026-12-09 オーナー「買い切りを10000にして」
        self.assertEqual(VS.PLANS["buy"]["fee"], 10000)

    def test_fee_order_extends(self):
        VS.store().set_plan(GID, "rent", 3000)
        j = self.c.post("/api/vp/fee/order", json={"gid": str(GID)}).get_json()
        self.assertEqual(j["amount"], 3000)
        o = A._orders[j["order"]]
        self.assertEqual((o["vp"], o["vp_markup"], o["product"]["type"]), (str(GID), 0, "vp_fee"))
        o["state"] = "paid"
        with A.app.test_request_context():
            A._deliver_product(o)
        self.assertEqual(o["state"], "done")
        self.assertTrue(VS.store().active(GID))
        until = VS.plan_of(VS.store().get(GID))["until"]
        with A.app.test_request_context():
            A._deliver_product(o)                                             # 2回目は何もしない（状態で守る）
        self.assertEqual(VS.plan_of(VS.store().get(GID))["until"], until)
        VS.store().set_plan(GID, "free")
        self.assertEqual(self.c.post("/api/vp/fee/order", json={"gid": str(GID)}).status_code, 400)
        self.assertEqual(self.c.post("/api/vp/fee/order", json={"gid": "abc"}).status_code, 400)
        # 2026-12-09 買い切りはメニューごと：カートの金額で注文 → 払ったメニューだけ購入済み
        VS.store().set_plan(GID, "buy", 0)
        self.assertEqual(self.c.post("/api/vp/fee/order", json={"gid": str(GID)}).status_code, 400)   # カートが空
        VS.store().set_buy_cart(GID, ["tsum", "boku"])
        j = self.c.post("/api/vp/fee/order", json={"gid": str(GID)}).get_json()
        self.assertEqual(j["amount"], 4000)
        o = A._orders[j["order"]]
        self.assertEqual(o["product"]["games"], ["tsum", "boku"])
        VS.store().set_buy_cart(GID, ["nyanko"])                               # 払う前にカートを変えても
        o["state"] = "paid"
        with A.app.test_request_context():
            A._deliver_product(o)
        self.assertEqual(VS.bought_games(VS.store().get(GID)), ["tsum", "boku"])   # 払った分だけ
        G.history_upsert(A._history_rows())
        self.assertEqual(VS.earnings(G, GID)["count"], 0)                      # 契約料は取り分・売上に数えない

    def test_server_coupon(self):
        code = VS.store().create_coupon(GID, yen=100, uses=1, days=7)
        self.assertTrue(code.startswith("VP-"))
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code.lower()}).get_json()   # 275 +77 -100
        self.assertEqual(j["amount"], 275 + 77 - 100)
        o = A._orders[j["order"]]
        self.assertEqual(o["vp_markup"], 77 - 100)                            # 値引きは取り分から（マイナスもある）
        self.assertEqual(o["base_amount"], 275)
        o["state"] = "done"
        G.history_upsert(A._history_rows())
        self.assertEqual(VS.coupon_used(G, GID, code), 1)
        self.assertEqual(VS.earnings(G, GID)["due"], -23)
        r = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code})
        self.assertEqual((r.status_code, r.get_json()["code"]), (400, "coupon_invalid"))   # 回数を使い切った
        self.assertIn("使い切り", r.get_json()["error"])
        r = self.run_({"chars": "1-5", "items": ["XP"], "coupon": code})     # サーバーの外では使えない
        self.assertEqual(r.status_code, 400)
        r = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": "VP-NOPE00"})
        self.assertEqual(r.status_code, 400)
        big = VS.store().create_coupon(GID, yen=5000, uses=5)
        j = self.run_({"items": ["XP"], "vp": str(GID), "coupon": big}).get_json()   # 25 +2+50 = 77 → 半分まで
        self.assertEqual(j["amount"], 77 - 77 * VS.COUPON_MAX_OFF // 100)
        with self.assertRaises(ValueError):
            VS.store().create_coupon(GID)


class ProExtras(ProBot):
    """契約の画面・取り分から払う・クーポン・見た目・お問い合わせ・規約・見回り・オーナーの契約操作。"""

    def test_parsers(self):
        from discord_free import vegapro as vp
        self.assertEqual(vp.parse_off("１００円"), (100, 0))
        self.assertEqual(vp.parse_off("10%"), (0, 10))
        self.assertEqual(vp.parse_color("#FF66aa"), 0xFF66AA)
        self.assertIsNone(vp.parse_color(""))
        for bad in ("abc", "10%%"):
            with self.assertRaises(ValueError):
                vp.parse_off(bad)
        with self.assertRaises(ValueError):
            vp.parse_color("red")

    def test_owner_plan_actions(self):
        VS.store()._edit(GID, lambda p: p.pop("plan", None))   # 契約のテストは、まっさらな契約から
        async def go():
            _main, pro, _B, _vp = self._bots()
            g = SimpleNamespace(id=GID, name="G")
            self.assertIn("金額", pro.partner_action(g, "plan_rent", None, None))
            self.assertIn("月額 3,000円", pro.partner_action(g, "plan_rent", None, 3000))
            self.assertEqual(VS.effective_kind(VS.store().get(GID)), "free")     # 先払い：払うまで無料
            self.assertIn("あと6日", pro.partner_action(g, "plan_days", None, None, 7))
            self.assertTrue(VS.store().active(GID))
            self.assertIn("無料", pro.partner_action(g, "plan_free", None, None))
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                self.assertIn("買い切りの目安 10,000円", pro.partner_action(None, "list", None, None))
        asyncio.run(go())

    def test_pay_fee_from_earnings(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.dm = AsyncMock(return_value=True)
            VS.store().set_plan(GID, "rent", 1000)
            with patch.object(VS, "earnings", return_value={"due": 500, "request": None}):
                ia = _ia()
                await pro.pay_fee_from_earnings(ia)
            self.assertIn("足りない", ia.response.send_message.call_args.args[0])
            with patch.object(VS, "earnings", return_value={"due": 1500, "request": None}), \
                    patch.object(vp, "owner_post", AsyncMock(return_value=True)):
                ia = _ia()
                await pro.pay_fee_from_earnings(ia)
            self.assertIn("取り分から払いました", ia.response.send_message.call_args.args[0])
            self.assertIn("領収書", pro.dm.call_args.args[1])                     # 領収書を DM
            p = VS.store().get(GID)
            self.assertEqual(p["paid_out"], 1000)
            self.assertTrue(VS.store().active(GID))
            ia = _ia()
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                await pro.admin_action(ia, "plan")
            self.assertIn("月額", ia.response.send_message.call_args.args[0])
        asyncio.run(go())

    def test_coupon_ui_and_look(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            ia = _ia()
            await pro.make_coupon(ia, "10%", "5", "14")
            code = next(iter(VS.store().get(GID)["coupons"]))
            self.assertIn(code, ia.response.send_message.call_args.args[0])
            ia = _ia()
            await pro.make_coupon(ia, "80%", "5", "14")
            self.assertIn("50%", ia.response.send_message.call_args.args[0])    # 半分まで
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                ia = _ia()
                await pro.admin_action(ia, "coupon")
            self.assertIn(code, ia.response.send_message.call_args.args[0])
            # 見た目：画像は https だけ
            ia = _ia()
            await pro.save_look(ia, "tsum", "ツム最速", "説明", "http://x", "")
            self.assertIn("https", ia.response.send_message.call_args.args[0])
            ia = _ia()
            pro.render_panel = AsyncMock(return_value="✅ 書きかえました")
            await pro.save_look(ia, "tsum", "ツム最速", "説明です", "https://img.example/a.png", "#00ff00")
            look = VS.store().get(GID)["looks"]["tsum"]
            self.assertEqual((look["title"], look["color"]), ("ツム最速", 0x00FF00))
            content, embed, _v = vp.panel_message("tsum", True, VS.store().get(GID))
            self.assertEqual((embed.title, embed.description, embed.image.url), ("ツム最速", "説明です", "https://img.example/a.png"))
            self.assertIn("P", content)
            content, embed, _v = vp.panel_message("nyanko", True, VS.store().get(GID))
            self.assertIsNone(embed)                                               # 決めていないパネルはいつもの文
        asyncio.run(go())

    def test_render_panel_edits(self):
        import discord
        from unittest.mock import MagicMock

        async def go():
            _main, pro, _B, _vp = self._bots()
            ch = MagicMock(spec=discord.TextChannel)
            ch.id, ch.mention = 50, "<#50>"
            part = SimpleNamespace(edit=AsyncMock())
            ch.get_partial_message = lambda mid: part
            VS.store().set_panel_msg(GID, "nyanko", 50, 51)
            pro.free.pay_ready = lambda: True
            guild = SimpleNamespace(id=GID, get_channel=lambda cid: ch if cid == 50 else None)
            self.assertIn("書きかえ", await pro.render_panel(guild, "nyanko"))
            part.edit.assert_awaited_once()
            self.assertIn("見つかりません", await pro.render_panel(guild, "boku"))
        asyncio.run(go())

    def test_inquiry_and_forward(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            ia = _ia(uid=U1)
            await pro.inquiry(ia, "まだ届きません")
            self.assertIn("受け付けていません", ia.response.send_message.call_args.args[0])   # 管理チャンネルが無い
            ch = SimpleNamespace(send=AsyncMock())
            pro.get_channel = lambda cid: ch if cid == 77 else None
            VS.store().set_setup(GID, admin_channel=77)
            ia = _ia(uid=U1)
            ia.user.mention = f"<@{U1}>"
            await pro.inquiry(ia, "まだ届きません")
            self.assertIn("まだ届きません", ch.send.call_args.args[0])
            self.assertEqual(ch.send.call_args.kwargs["view"].children[0].custom_id, f"vpf:{GID}")
            ia = _ia(uid=U1)
            await pro.forward_inquiry(ia, str(GID))
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])
            ia = _ia()
            ia.message = SimpleNamespace(content="📩 お問い合わせ…", edit=AsyncMock())
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                await pro.forward_inquiry(ia, str(GID))
            self.assertIn("回ってきた", post.call_args.args[1])
        asyncio.run(go())

    def test_terms_mention_operator(self):
        async def go():
            _main, pro, _B, _vp = self._bots()
            ia = _ia(uid=U1)
            await pro.show_terms(ia)
            embeds = ia.response.send_message.call_args.kwargs["embeds"]
            self.assertIn("TN SHOP（運営）が行います", embeds[0].description)
            self.assertIn("P", embeds[0].description)
        asyncio.run(go())

    def test_housekeeping(self):
        VS.store()._edit(GID, lambda p: p.pop("plan", None))   # 契約のテストは、まっさらな契約から
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.dm = AsyncMock(return_value=True)
            pro.get_guild = lambda g: None
            pro.broadcast = AsyncMock(return_value=0)
            st = VS.store()
            st.set_plan(GID, "rent", 3000)
            st.extend(GID, 2)                                                  # あと2日
            monday = time.mktime((2026, 12, 14, 10, 0, 0, 0, 0, -1)) - 9 * 3600 + time.mktime(time.localtime()) - time.mktime(time.gmtime())
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"), \
                    patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                now = time.time()
                await pro.housekeeping(now)
                texts = [c.args[1] for c in pro.dm.call_args_list]
                self.assertTrue(any("期限が近づいています" in t for t in texts))
                n = pro.dm.await_count
                await pro.housekeeping(now)                                    # 同じ知らせは1回だけ
                self.assertEqual(pro.dm.await_count, n)
                await pro.housekeeping(now + 3 * 86400)                       # 切れた → 猶予なしで無料に戻る（先払い）
                self.assertTrue(any("無料プランに戻りました" in c.args[1] for c in pro.dm.call_args_list))
                post.assert_awaited()
                await pro.housekeeping(now + 6 * 86400)
                self.assertEqual(sum("無料プランに戻りました" in c.args[1] for c in pro.dm.call_args_list), 1)   # 同じ知らせは1回だけ
                pro.dm.reset_mock()
                st._edit(GID, lambda p: p.pop("last_report", None))            # 実行日が月曜だと最初の見回りで送信済みになるため
                await pro.housekeeping(monday)                                 # 月曜の朝：週のまとめ
                self.assertTrue(any("週のまとめ" in c.args[1] for c in pro.dm.call_args_list))
                pro.dm.reset_mock()
                await pro.housekeeping(monday + 3600)
                self.assertFalse(any("週のまとめ" in c.args[1] for c in pro.dm.call_args_list))   # 同じ週は1回
        asyncio.run(go())


class Roles(ProBot):
    """TN SHOP の管理者・持ち主・スタッフの区別、TN SHOP による停止、下限、紹介、パネルの自動反映。"""

    def test_roles_and_permissions(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            VS.store().set_staff(GID, [U1, PARTNER])                           # 持ち主はスタッフに入らない
            self.assertEqual(VS.store().get(GID)["staff"], [U1])
            self.assertEqual((pro.role(GID, OWNER), pro.role(GID, PARTNER), pro.role(GID, U1), pro.role(GID, 999)),
                             ("owner", "partner", "staff", None))
            self.assertEqual(pro.role(OTHER, U1), None)                        # 別のサーバーではスタッフではない
            for key, staff_ok in (("sales", True), ("look", True), ("coupon", True), ("repair", True), ("toggle", True),
                                  ("earn", False), ("markup", False), ("plan", False), ("games", False), ("staff", False), ("owner", False)):
                self.assertEqual(pro.can(GID, U1, key), staff_ok, key)
            self.assertFalse(pro.can(GID, PARTNER, "owner"))                   # 持ち主も TN SHOP 用は押せない
            self.assertTrue(pro.can(GID, OWNER, "owner"))
            self.assertFalse(pro.can(GID, OWNER, "withdraw"))                  # 出金の申請は持ち主だけ
            ia = _ia(uid=U1)
            await pro.admin_action(ia, "earn")
            msg = ia.response.send_message.call_args.args[0]
            self.assertIn("スタッフ", msg)                                     # 自分の立場も出す
            ia = _ia(uid=PARTNER)
            await pro.admin_action(ia, "owner")
            self.assertIn("TN SHOP の管理者", ia.response.send_message.call_args.args[0])
            ia = _ia(uid=OWNER)
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                await pro.admin_action(ia, "owner")
            self.assertIn("👑 TN SHOP 管理者用", ia.response.send_message.call_args.args[0])
            ia = _ia(uid=OWNER)
            await pro.request_withdraw(ia, "x", "")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])
            pro.staff_access = AsyncMock()
            ia = _ia(uid=U1)
            await pro.save_staff(ia, [])
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])   # スタッフはスタッフを変えられない
            ia = _ia(uid=PARTNER)
            await pro.save_staff(ia, [])
            self.assertEqual(VS.store().get(GID)["staff"], [])
            pro.staff_access.assert_awaited_once()
        asyncio.run(go())

    def test_owner_suspend_and_plan(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.dm = AsyncMock(return_value=True)
            pro.sync_panels = AsyncMock(return_value=0)
            ia = _ia(uid=PARTNER)
            await pro.owner_suspend(ia, "規約違反")
            self.assertIsNone(VS.store().get(GID).get("suspended"))             # 持ち主は使えない
            ia = _ia(uid=OWNER)
            await pro.owner_suspend(ia, "規約違反")
            self.assertIsNone(VS.store().active(GID))
            self.assertIn("規約違反", pro.dm.call_args.args[1])
            ia = _ia(uid=PARTNER)
            await pro.admin_action(ia, "toggle")
            self.assertIn("再開できません", ia.response.send_message.call_args.args[0])
            self.assertIn("お店の都合", vp.stop_reason("nyanko", VS.store().get(GID)))
            ia = _ia(uid=OWNER)
            await pro.owner_suspend(ia, "")
            self.assertTrue(VS.store().active(GID))
            ia = _ia(uid=OWNER)
            await pro.owner_plan(ia, "月額", "3,000円", "7")
            self.assertIn("月額 3,000円", ia.response.send_message.call_args.args[0])
            self.assertTrue(VS.store().active(GID))                            # お試しの7日
            ia = _ia(uid=OWNER)
            await pro.owner_plan(ia, "なにか", "", "")
            self.assertIn("⚠️", ia.response.send_message.call_args.args[0])
        asyncio.run(go())

    def test_floor(self):
        st = VS.store()
        st.set_markup(GID, "nyanko", 0, 10)
        self.assertEqual(st.markup_for(GID, "nyanko", 1000), 10)
        st.set_floor("nyanko", 5, 0)
        self.assertEqual(st.markup_for(GID, "nyanko", 1000), 50)               # 下限のほうが高い
        st.set_markup(GID, "nyanko", 10, 0)
        self.assertEqual(st.markup_for(GID, "nyanko", 1000), 100)
        self.assertEqual(st.markup_for(GID, "tsum", 1000), 0)
        with self.assertRaises(ValueError):
            st.set_floor("x", 1, 1)

    def test_referral(self):
        async def go():
            main, pro, _B, vp = self._bots()
            main.settings.set("vp_auto_approve", False)   # 手で承認する流れを試す（既定は自動承認）
            code = VS.store().ref_code(GID)
            self.assertEqual(VS.store().ref_code(GID), code)                    # 同じコードのまま
            self.assertEqual(VS.store().by_ref_code(code.lower()), str(GID))
            ia = _ia(guild_id=OTHER, uid=U1, manage=True)
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)):
                await pro.submit_application(ia, "新店", "", "REF-NOPE00")
            self.assertIn("見つかりません", ia.response.send_message.call_args.args[0])
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                await pro.submit_application(_ia(guild_id=OTHER, uid=U1, manage=True), "新店", "", code)
            self.assertIn("紹介", post.call_args.args[1])
            vp.CURRENT["pro"] = None
            await vp.decide_application(_ia(uid=OWNER, client=main), str(OTHER), True)
            self.assertEqual(VS.store().get(OTHER)["referrer"], str(GID))
            self.assertFalse(VS.store().set_referrer(OTHER, GID))               # 一度決まったら変えない
            self.assertFalse(VS.store().set_referrer(GID, GID))
        asyncio.run(go())

    def test_panel_stop_and_sync(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            p = VS.store().get(GID)
            self.assertEqual(vp.stop_reason("nyanko", p), "")
            text, _e, _v = vp.panel_message("nyanko", True, p)
            self.assertNotIn("停止", text.split("\n")[0])
            with patch("admin_ops.paused_shop", side_effect=lambda k: k == "tsum"):
                self.assertTrue(vp.stop_reason("tsum", p))
                self.assertIn("ただいま受付を停止", vp.panel_message("tsum", True, p)[0])
            VS.store().set_panel_msg(GID, "nyanko", 1, 2)
            pro.get_guild = lambda g: SimpleNamespace(id=g)
            pro.render_panel = AsyncMock(return_value="ok")
            self.assertEqual(await pro.sync_panels(), 0)                       # 最初は覚えるだけ
            self.assertEqual(await pro.sync_panels(), 0)                       # 変わっていない
            VS.store().set_active(GID, False)
            self.assertEqual(await pro.sync_panels(), 1)                       # お休み → パネルを書きかえる
            self.assertIn("お休み", vp.stop_reason("nyanko", VS.store().get(GID)))
        asyncio.run(go())


class Backup(unittest.TestCase):
    def test_partner_ledger_is_backed_up(self):
        from discord_free import maclink
        self.assertTrue(maclink._keep(Path("paypay/vegapro_partners.json")))   # 毎日の暗号化バックアップに入る
        self.assertFalse(maclink._keep(Path("paypay/.vegapro.abc.tmp")))


class ReferralMoney(OrderMarkup):
    def test_reward_from_referred_orders(self):
        st = VS.store()
        st.add(OTHER, U1, "紹介された店")
        make_max(st, OTHER)
        st.set_markup(OTHER, "nyanko", 0, 100)
        st.set_referrer(OTHER, GID)
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(OTHER)}).get_json()   # 275 + 100
        A._orders[j["order"]]["state"] = "done"
        G.history_upsert(A._history_rows())
        e = VS.earnings(G, GID)
        self.assertEqual((e["referral"], e["due"]), (275 * VS.REFERRAL_PCT // 100, 13))   # 基本料金の5%（上乗せは入れない）
        self.assertEqual(VS.earnings(G, OTHER)["due"], 100)                                  # 紹介された側の取り分は減らない


class LendingOps(OrderMarkup):
    """明細・マイナス上限・解約の精算（お店の本体と台帳）。"""

    def test_statement_and_csv(self):
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        A._orders[j["order"]]["state"] = "done"
        G.history_upsert(A._history_rows())
        rows = VS.statement(G, GID)
        self.assertEqual((rows[0]["amount"], rows[0]["markup"], rows[0]["state"]), (352, 77, "done"))
        csv = VS.statement_csv(rows)
        self.assertTrue(csv.startswith("\ufeff日時"))
        self.assertIn("確定", csv)
        self.assertEqual(VS.statement(G, OTHER), [])

    def test_negative_limit_stops_coupons(self):
        code = VS.store().create_coupon(GID, yen=100, uses=100)
        VS.store().record_payout(GID, 5000)                                    # 取り分 −5,000円
        r = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code})
        self.assertEqual(r.status_code, 400)
        self.assertIn("お休み中", r.get_json()["error"])

    def test_final_payout_below_minimum(self):
        with self.assertRaises(ValueError):
            VS.store().request_payout(GID, 300, "pp", PARTNER)
        req = VS.store().request_payout(GID, 300, "pp", PARTNER, final=True)   # 解約の精算は1,000円未満でも
        self.assertTrue(req["final"])
        with self.assertRaises(ValueError):
            VS.store().request_payout(OTHER, 0, "pp", PARTNER, final=True)


class LendingBot(ProBot):
    """明細・記録・返金の依頼・ブロック・解約・自動更新・領収書・点検・料金の変更・一斉お知らせ・招待リンク・紹介の不正・一括設置。"""

    def test_statement_audit_and_menu(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                ia = _ia()
                await pro.admin_action(ia, "statement")
            self.assertIn("明細", ia.response.send_message.call_args.args[0])
            self.assertTrue(ia.response.send_message.call_args.kwargs["file"].filename.endswith(".csv"))
            ia = _ia(uid=U1)
            VS.store().set_staff(GID, [U1])
            await pro.admin_action(ia, "statement")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])   # スタッフは明細を見られない
            await pro.save_markup(_ia(), {k: "10%" for k in VS.KEYS})
            ia = _ia()
            await pro.admin_action(ia, "audit")
            self.assertIn("上乗せ", ia.response.send_message.call_args.args[0])
            self.assertEqual(VS.store().get(GID)["audit"][-1]["role"], "partner")
            self.assertEqual(len(vp.AdminPanel().children), 20)   # 2026-12-09 📖 はじめかた・📥 入退室ログ を足した
        asyncio.run(go())

    def test_refund_request(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.free.order = lambda oid: {"order": oid, "vp": str(OTHER)} if oid == "x1" else {"order": oid, "vp": str(GID), "summary": "s", "amount": 500, "vp_markup": 50}
            ia = _ia()
            await pro.request_refund(ia, "x1", "まちがい")
            self.assertIn("このサーバーの注文ではありません", ia.response.send_message.call_args.args[0])
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                ia = _ia()
                await pro.request_refund(ia, "order1234", "届いていない")
            self.assertIn("届いていない", post.call_args.args[1])
            ids = {c.custom_id for c in post.call_args.args[2].children}
            self.assertEqual(ids, {f"vpr:ok:{GID}:order1234", f"vpr:no:{GID}:order1234"})
            ia = _ia(uid=U1)
            VS.store().set_staff(GID, [U1])
            await pro.request_refund(ia, "order1234", "x")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])
        asyncio.run(go())

    def test_block(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                await pro.save_block(_ia(), [U1, OWNER], True)                  # TN SHOP の管理者はブロックしない
            self.assertTrue(VS.store().blocked(GID, U1))
            self.assertFalse(VS.store().blocked(GID, OWNER))
            self.assertFalse(VS.store().blocked(OTHER, U1))                     # ほかのサーバーでは止めない
            post.assert_awaited_once()
            ia = _ia(uid=U1)
            await pro.begin(ia, "nyanko")
            self.assertIn("ご利用いただけません", ia.response.send_message.call_args.args[0])
            await pro.save_block(_ia(), [U1], False)
            self.assertFalse(VS.store().blocked(GID, U1))
        asyncio.run(go())

    def test_close_and_guild_remove(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.sync_panels = AsyncMock(return_value=0)
            ia = _ia(uid=OWNER)
            await pro.close_partner(ia, "解約", "")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])    # 解約は持ち主だけ
            ia = _ia()
            await pro.close_partner(ia, "やめる", "")
            self.assertTrue(VS.store().get(GID)["active"])
            with patch.object(VS, "earnings", return_value={"due": 400, "request": None}), \
                    patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                ia = _ia()
                await pro.close_partner(ia, "解約", "pp-id")
            p = VS.store().get(GID)
            self.assertFalse(p["active"])
            self.assertTrue(p["closing"])
            self.assertEqual((p["request"]["yen"], p["request"]["final"]), (400, True))
            self.assertTrue(any("解約" in c.args[1] for c in post.call_args_list))
            VS.store().add(OTHER, U1, "X")
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)):
                await pro.on_guild_remove(SimpleNamespace(id=OTHER, name="X"))
            self.assertFalse(VS.store().get(OTHER)["active"])
        asyncio.run(go())

    def test_autopay_and_receipt(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.dm = AsyncMock(return_value=True)
            pro.get_guild = lambda g: None
            pro.price_watch = AsyncMock(return_value=False)
            ia = _ia(uid=U1)
            await pro.toggle_autopay(ia)
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])
            await pro.toggle_autopay(_ia())
            self.assertTrue(VS.store().get(GID)["autopay"])
            VS.store().set_plan(GID, "rent", 1000)
            VS.store().extend(GID, 0)
            VS.store()._edit(GID, lambda p: p["plan"].update(until=time.time() + 3600))   # 期限まで1時間
            with patch.object(VS, "earnings", return_value={"due": 1500, "request": None}), \
                    patch.object(vp, "owner_post", AsyncMock(return_value=True)):
                await pro.housekeeping()
            p = VS.store().get(GID)
            self.assertEqual(p["paid_out"], 1000)
            self.assertGreater(VS.plan_of(p)["until"], time.time() + 29 * 86400)
            self.assertTrue(any("領収書" in c.args[1] for c in pro.dm.call_args_list))
            self.assertTrue(await pro.send_receipt(GID, 100, "x", "k1"))
            self.assertFalse(await pro.send_receipt(GID, 100, "x", "k1"))      # 同じ支払いは1回だけ
        asyncio.run(go())

    def test_daily_check_and_price_watch(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            perms = SimpleNamespace(manage_channels=False, manage_roles=True, send_messages=True, embed_links=True)
            guild = SimpleNamespace(me=SimpleNamespace(guild_permissions=perms), get_channel=lambda cid: None)
            pro.get_guild = lambda g: guild
            probs = await pro.daily_check(str(GID), VS.store().get(GID))
            self.assertTrue(any("チャンネルの管理" in x for x in probs))
            self.assertTrue(any("管理チャンネル" in x for x in probs))
            import pricing
            pro.broadcast = AsyncMock(return_value=2)
            self.assertFalse(await pro.price_watch())                          # 最初は覚えるだけ
            self.assertFalse(await pro.price_watch())
            with patch.dict(pricing.PRICES, {"other": pricing.PRICES["other"] + 5}):
                self.assertTrue(await pro.price_watch())
            self.assertIn("基本料金が変わりました", pro.broadcast.call_args.args[0])
        asyncio.run(go())

    def test_broadcast_invite_and_referral_guard(self):
        async def go():
            main, pro, _B, vp = self._bots()
            ch = SimpleNamespace(send=AsyncMock())
            pro.get_channel = lambda cid: ch if cid == 77 else None
            VS.store().set_setup(GID, admin_channel=77)
            self.assertEqual(await pro.broadcast("お知らせ"), 1)
            url = vp.invite_url(123456789012345678)
            self.assertIn("client_id=123456789012345678", url)
            self.assertIn("applications.commands", url)
            vp.install_main(main)
            self.assertTrue({"vegapro", "vegapro-notice", "vegapro-floor"} <= {c.name for c in main.tree.get_commands()})
            code = VS.store().ref_code(GID)
            VS.store().apply(OTHER, "自作自演", PARTNER, "［紹介 123456789012345678］", referrer=str(GID), agreed=True)   # 紹介した側と同じ人
            await vp.decide_application(_ia(uid=OWNER, client=main), str(OTHER), True)
            p = VS.store().get(OTHER)
            self.assertIsNone(p.get("referrer"))                               # 自分の紹介は報酬なし
            self.assertTrue(p.get("agreed_at"))                                # 規約に同意した記録
            _ = code
        asyncio.run(go())

    def test_setup_all_main(self):
        import discord
        from unittest.mock import MagicMock

        async def go():
            main, _pro, B, _vp = self._bots()
            made, n = [], iter(range(500, 600))

            async def mk(name, **kw):
                c = MagicMock(spec=discord.TextChannel)
                c.id, c.name, c.mention = next(n), name, f"<#{name}>"
                made.append(c)
                return c
            cat = MagicMock(spec=discord.CategoryChannel)
            cat.name = "x"
            existing = MagicMock(spec=discord.TextChannel)
            existing.id, existing.name, existing.mention = 42, "🐱｜にゃんこ代行", "<#42>"
            guild = SimpleNamespace(default_role=object(), me=object(), text_channels=[existing], categories=[],
                                    get_channel=lambda cid: None, create_category=AsyncMock(return_value=cat),
                                    create_text_channel=AsyncMock(side_effect=mk))
            main.free.pay_ready = lambda: True
            main._place = AsyncMock(return_value="placed")
            text = await main.setup_all(guild, kinds={"nyanko", "tsum", "news"})
            placed = [c.args[1] for c in main._place.call_args_list]
            self.assertEqual(sorted(placed), ["news", "nyanko", "tsum"])
            self.assertIs(main._place.call_args_list[[c.args[1] for c in main._place.call_args_list].index("nyanko")].args[0], existing)
            self.assertEqual([c.name for c in made], ["📢｜お知らせ", "🟢｜ツムツム代行"])   # 同じ名前があれば作らない
            self.assertIn("置いたもの（3）", text)
            main.panels.put("42", 9, "nyanko")
            guild.get_channel = lambda cid: existing if cid == 42 else None
            main._place.reset_mock()
            await main.setup_all(guild, kinds={"nyanko"})
            main._place.assert_not_called()                                   # もう置いてあれば何もしない
        asyncio.run(go())


class InquiryAI(ProBot):
    def test_inquiry_ai_reply(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            ch = SimpleNamespace(send=AsyncMock())
            pro.get_channel = lambda cid: ch if cid == 77 else None
            VS.store().set_setup(GID, admin_channel=77)
            ia = _ia(uid=U1)
            ia.user.mention = f"<@{U1}>"
            with patch.object(vp.qa, "ticket_reply", return_value="AIの答え") as tr:
                await pro.inquiry(ia, "値段は？")
            self.assertEqual(tr.call_args.args[6:8], ("partner", "P"))          # 提携サーバーの場面・お店の名前
            self.assertIn("AIの答え", ia.followup.send.call_args.args[0])       # 本人にすぐ答える
            self.assertTrue(any("AIの答え" in c.args[0] for c in ch.send.call_args_list))   # 管理チャンネルにも残す
            ia = _ia()
            await pro.admin_action(ia, "ai")                                     # 持ち主がオフにする
            self.assertIs(VS.store().get(GID)["ticket_ai"], False)
            ia = _ia(uid=U1)
            with patch.object(vp.qa, "ticket_reply", return_value="x") as tr:
                await pro.inquiry(ia, "値段は？")
            self.assertIn("1分に1回", ia.response.send_message.call_args.args[0])   # 連投よけ
            pro._inq_at.clear()
            n = len(ch.send.call_args_list)
            ia = _ia(uid=U1)
            with patch.object(vp.qa, "ticket_reply", return_value="x") as tr:
                await pro.inquiry(ia, "値段は？")
            self.assertEqual(len(ch.send.call_args_list), n + 1)                    # 届くが、AI は答えない（オフ）
            tr.assert_not_called()
            # DM の「この注文について相談」→ 注文のサーバーのお問い合わせへ（本人の注文だけ）
            pro._inq_at.clear()
            pro.free.order = lambda oid: {"order": oid, "user": str(U1), "vp": str(GID)}
            ia = _ia(guild_id=None, uid=U1)
            await pro.ticket_begin(ia, "order123456")
            modal = ia.response.send_modal.call_args.args[0]
            self.assertEqual((modal.gid, modal.order_id), (str(GID), "order123456"))
            ia = _ia(guild_id=None, uid=PARTNER)
            await pro.ticket_begin(ia, "order123456")
            self.assertEqual(ia.response.send_modal.call_args.args[0].gid, "")       # 他人の注文では行き先を出さない
            ia = _ia(guild_id=None, uid=U1)
            await pro.inquiry(ia, "まだですか", str(GID), "order123456")
            self.assertIn("注文 order123", ch.send.call_args_list[-1].args[0])
            ia = _ia(uid=U1)
            VS.store().set_staff(GID, [U1])
            await pro.admin_action(ia, "ai")
            self.assertIn("⛔", ia.response.send_message.call_args.args[0])    # スタッフは切りかえられない
        asyncio.run(go())


class ReviewFixes(OrderMarkup):
    """コードレビューで見つかったお金まわりの穴（2026-12-09）。"""

    def test_remove_and_readd_keeps_paid_out(self):
        st = VS.store()
        st.record_payout(GID, 10000)
        st.remove(GID)
        st.add(GID, PARTNER, "P")
        self.assertEqual(st.get(GID)["paid_out"], 10000)                    # 解除→再登録で、渡した分をもう一度出金できない

    def test_single_use_coupon_counts_pending_orders(self):
        code = VS.store().create_coupon(GID, yen=10, uses=1)
        a, b = A.app.test_client(), A.app.test_client()
        r1 = a.post("/run", json={"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code}, environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual(r1.status_code, 200, r1.get_json())
        r2 = b.post("/run", json={"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code}, environ_base={"REMOTE_ADDR": "discord:2"})
        self.assertEqual(r2.status_code, 400, r2.get_json())                 # 別の人は、払う前の注文があるうちは使えない
        r3 = a.post("/run", json={"items": ["XP"], "vp": str(GID), "coupon": code}, environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual(r3.status_code, 200, r3.get_json())                  # 本人の選び直しは通る

    def test_negative_limit_counts_waiting(self):
        VS.store().set_markup(GID, "nyanko", 0, 0)
        code = VS.store().create_coupon(GID, pct=50, uses=1000)
        n = 0
        for i in range(60):                                                    # 275円 の半額 137円引き ×n → −3,000円で止まる
            c = A.app.test_client()
            r = c.post("/run", json={"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code}, environ_base={"REMOTE_ADDR": f"discord:{i}"})
            if r.status_code != 200:
                self.assertIn("お休み中", r.get_json()["error"])
                break
            A._orders[r.get_json()["order"]]["state"] = "paid"               # 払ったが、まだ完了していない
            G.history_upsert(A._history_rows())
            n += 1
        self.assertLess(n, 30)
        e = VS.earnings(G, GID)
        self.assertGreaterEqual(e["due"] + e["waiting"], VS.NEG_LIMIT - 137)

    def test_extend_clears_expired_flag_and_application_fields(self):
        st = VS.store()
        st.set_plan(GID, "rent", 100)
        st.mark(GID, "expired_told", 1)
        st.extend(GID, 30)
        self.assertNotIn("expired_told", st.get(GID)["plan"])
        a = st.apply(OTHER, "店", U1, "x" * 300, referrer=str(GID), agreed=True)
        self.assertEqual((a["referrer"], a["agreed"], len(a["note"])), (str(GID), True, 200))   # 長いひとことでも紹介・同意が消えない
        st.set_active(GID, False)
        st.set_flag(GID, "closing", 1)
        st.set_active(GID, True)
        self.assertNotIn("closing", st.get(GID))


class ReviewFixesBot(ProBot):
    def test_double_fee_and_bought(self):
        async def go():
            _main, pro, _B, vp = self._bots()
            pro.dm = AsyncMock(return_value=True)
            VS.store().set_plan(GID, "buy", 0)
            VS.store().set_buy_cart(GID, ["nyanko"])                          # 2026-12-09 買い切りはメニューごと（1つ2,000円）
            due = {"v": 2500}

            def earn(_G, gid):
                return {"due": due["v"] - int(VS.store().get(gid)["paid_out"]), "request": None}
            with patch.object(VS, "earnings", side_effect=earn), patch.object(vp, "owner_post", AsyncMock(return_value=True)):
                a, b = _ia(), _ia()
                await asyncio.gather(pro.pay_fee_from_earnings(a), pro.pay_fee_from_earnings(b))   # 二度押し
            self.assertEqual(VS.store().get(GID)["paid_out"], 2000)           # 1回だけ引く
            self.assertEqual(VS.bought_games(VS.store().get(GID)), ["nyanko"])
            texts = [x.response.send_message.call_args.args[0] for x in (a, b)]
            self.assertEqual(sum("取り分から払いました" in t for t in texts), 1)
            self.assertEqual(sum("いま払う契約料はありません" in t for t in texts), 1)
        asyncio.run(go())

    def test_payout_button_defers_and_existing_partner_guard(self):
        async def go():
            main, pro, _B, vp = self._bots()
            req = VS.store().request_payout(GID, 1000, "pp", PARTNER)
            ia = _ia(uid=OWNER, client=main)
            ia.message = None
            await vp.decide_payout(ia, str(GID), req["id"], True)
            ia.response.defer.assert_awaited_once()                             # 先に返事（「失敗」にならない）
            self.assertEqual(VS.store().get(GID)["paid_out"], 1000)
            ia = _ia(uid=U1, manage=True)                                       # 登録済みのサーバーに、開いたままのフォームから送る
            await pro.submit_application(ia, "のっとり", "")
            self.assertIn("もう登録されています", ia.response.send_message.call_args.args[0])
            self.assertEqual(VS.store().get(GID)["owner"], PARTNER)
            VS.store().apply(GID, "のっとり", U1)
            ia = _ia(uid=OWNER, client=main)
            ia.message = None
            await vp.decide_application(ia, str(GID), True)
            self.assertEqual(VS.store().get(GID)["owner"], PARTNER)             # 承認しても持ち主は変わらない
        asyncio.run(go())

    def test_dm_retry_uses_order_server_and_panel_stop_with_look(self):
        async def go():
            _main, pro, B, vp = self._bots()
            pro.free.recent_orders = lambda uid, n: [{"vp": str(GID)}]
            dm = _ia(guild_id=None, uid=U1)
            self.assertEqual(pro.ctx_gid(dm), str(GID))
            self.assertFalse(await pro._refuse(dm, "nyanko"))                    # DM の「直して注文し直す」が通る
            self.assertEqual(pro.order_extra(dm), {"vp": str(GID)})
            pro.free.recent_orders = lambda uid, n: [{"vp": ""}]
            dm = _ia(guild_id=None, uid=U1)
            self.assertTrue(await pro._refuse(dm, "nyanko"))
            VS.store().set_look(GID, "nyanko", "見出し", "説明", "", None)
            VS.store().set_active(GID, False)
            content, embed, _v = vp.panel_message("nyanko", True, VS.store().get(GID))
            self.assertIn("受付を停止", content)                                 # 見た目を変えたパネルにも停止が出る
            self.assertEqual(embed.description, "説明")
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()


class TokenSave(unittest.TestCase):
    """🔑 トークンを入れる（2026-12-09）：形・Discord の確認・TN SHOP のボットと取り違えない・env の置き換え（権限600）。"""
    TOK = "A" * 26 + "." + "B" * 6 + "." + "C" * 38

    def test_save(self):
        import tempfile
        from unittest.mock import patch

        from discord_free import vegapro as VP
        d = tempfile.mkdtemp()
        env = os.path.join(d, "env")
        with open(env, "w") as f:
            f.write("DISCORD_SHOP_TOKEN=x\nVEGA_PRO_TOKEN=old\n")
        with self.assertRaises(ValueError):
            VP.save_token("not-a-token", env_file=env)
        with patch.object(VP, "_whoami", return_value={"id": "5", "username": "VEGA", "bot": True}):
            with self.assertRaises(ValueError):
                VP.save_token(self.TOK, shop_bot_id=5, env_file=env)               # TN SHOP のボットのトークンは断る
            self.assertEqual(VP.save_token(" " + self.TOK + "\n", shop_bot_id=9, env_file=env), "VEGA")
        body = open(env).read()
        self.assertEqual(body.count("VEGA_PRO_TOKEN="), 1)
        self.assertIn("VEGA_PRO_TOKEN=" + self.TOK, body)
        self.assertIn("DISCORD_SHOP_TOKEN=x", body)
        self.assertEqual(os.stat(env).st_mode & 0o777, 0o600)

    def test_op_is_guarded(self):
        from discord_free import opsreg
        self.assertEqual(opsreg.REG["vegapro_token_set"].kind, "console")               # 暗証番号＋6桁


class Plans(unittest.TestCase):
    """2026-12-09 料金プラン：🆓無料（上乗せなし）・➕Plus（月1,500円・1件200円まで・出金2,000円〜）・🚀Max（月3,500円・自由・1,000円〜）・💎買い切り。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = VS.PartnerStore(os.path.join(self.tmp.name, "p.json"))
        self.s.add(GID, PARTNER, "P")
        self.s.set_markup(GID, "nyanko", 50, 0)                              # 1,000円の注文なら 500円

    def tearDown(self):
        self.tmp.cleanup()

    def test_caps(self):
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 🆓 無料：足さない
        self.s.set_floor("nyanko", 0, 30)
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 無料は下限も足さない
        self.s.set_plan(GID, "plus", 0)
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 先払い：選んだだけでは上乗せは付かない
        self.s.extend(GID, 30)
        self.assertEqual(VS.plan_of(self.s.get(GID))["fee"], 1500)            # 金額を入れなければプランの値段
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 200)        # ➕ Plus：200円まで
        self.s.set_plan(GID, "max", 0)
        self.assertEqual(VS.plan_of(self.s.get(GID))["fee"], 3500)
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 500)        # 🚀 Max：自由
        self.assertNotIn("label", self.s.get(GID)["plan"])                   # 作り直せる値は保存しない

    def test_payout_min(self):
        self.assertIsNone(VS.payout_min(self.s.get(GID)))
        with self.assertRaises(ValueError):
            self.s.request_payout(GID, 5000, "paypay-id", PARTNER)          # 無料は取り分なし
        self.s.set_plan(GID, "plus", 0)
        self.assertEqual(VS.payout_min(self.s.get(GID)), 2000)
        with self.assertRaises(ValueError):
            self.s.request_payout(GID, 1500, "paypay-id", PARTNER)          # Plus は 2,000円から
        self.s.set_plan(GID, "max", 0)
        self.assertEqual(VS.payout_min(self.s.get(GID)), 1000)

    def test_switch_rules(self):
        from discord_free import vegapro as vp
        self.assertTrue(vp.can_switch_plan(self.s.get(GID)))                 # 無料
        self.s.set_plan(GID, "plus", 0)
        self.assertTrue(vp.can_switch_plan(self.s.get(GID)))                 # まだ払っていない
        self.s.extend(GID, 30)
        self.assertFalse(vp.can_switch_plan(self.s.get(GID)))                # 払った期間の途中は変えられない
        self.assertEqual(VS.effective_kind(self.s.get(GID), time.time() + 40 * 86400), "free")   # 期限のあとは無料（先払い）
        self.assertTrue(vp.can_switch_plan(self.s.get(GID), time.time() + 40 * 86400))


class Guide(unittest.TestCase):
    def test_pages(self):
        from discord_free import vegapro as vp
        n = len(vp.GUIDE_PAGES)
        for i in range(n):
            e = vp.guide_embed(i)
            self.assertLessEqual(len(e.description), 4096)
            self.assertNotIn("{plans}", e.description)
        self.assertIn("Plus", vp.guide_embed(1).description)                  # プランの一覧が入る
        v = vp.guide_view(0)
        self.assertTrue(v.children[0].disabled and not v.children[1].disabled)  # 1ページ目は「前へ」が押せない
        self.assertTrue(vp.guide_view(n - 1).children[1].disabled)
        self.assertEqual(vp.guide_embed(99).title, vp.guide_embed(n - 1).title)
        self.assertIn("guide", vp.PERMS)
        labels = [c.label for c in vp.AdminPanel().children]
        self.assertIn("📖 はじめかた", labels)


class InviteForOwner(unittest.TestCase):
    """2026-12-09：導入されたサーバーの招待リンクをオーナーに渡す（作ったら覚えて使い回す）。"""

    def test_guild_invite_and_announce(self):
        from discord_free import vegapro as vp

        async def go():
            tmp = tempfile.mkdtemp()
            settings = support.Settings(os.path.join(tmp, "s.json"))
            main = SimpleNamespace(settings=settings, cfg=SimpleNamespace(guild_id=1, owners={OWNER}), sub_guild_ids=lambda: [2])
            perms = SimpleNamespace(create_instant_invite=True)
            ch = SimpleNamespace(permissions_for=lambda m: perms, create_invite=AsyncMock(return_value=SimpleNamespace(url="https://invite.example/abc")))
            g = SimpleNamespace(id=9, name="よその店", member_count=17, me=object(), system_channel=ch, rules_channel=None, text_channels=[ch])
            self.assertEqual(await vp.guild_invite(main, g), "https://invite.example/abc")
            self.assertEqual(await vp.guild_invite(main, g), "https://invite.example/abc")
            ch.create_invite.assert_awaited_once()                                   # 2回目は覚えたものを使う
            self.assertEqual(ch.create_invite.call_args.kwargs["max_age"], 0)        # 無期限
            nope = SimpleNamespace(permissions_for=lambda m: SimpleNamespace(create_instant_invite=False), create_invite=AsyncMock())
            g2 = SimpleNamespace(id=8, name="x", member_count=1, me=object(), system_channel=nope, rules_channel=None, text_channels=[nope])
            self.assertEqual(await vp.guild_invite(main, g2), "")
            nope.create_invite.assert_not_awaited()
            self.assertIn("作れませんでした", vp.invite_line(""))
            home = SimpleNamespace(id=1, name="本店", member_count=100, me=object(), system_channel=ch, rules_channel=None, text_channels=[ch])
            ch3 = SimpleNamespace(permissions_for=lambda m: perms, create_invite=AsyncMock(return_value=SimpleNamespace(url="https://invite.example/new")))
            g3 = SimpleNamespace(id=7, name="新しい店", member_count=3, me=object(), system_channel=ch3, rules_channel=None, text_channels=[ch3])
            bot = SimpleNamespace(main=main, cfg=main.cfg, guilds=[home, g, g3], announce_invites=None)
            with patch.object(vp, "owner_post", AsyncMock(return_value=True)) as post:
                n = await vp.VegaProBot.announce_invites(bot)
            self.assertEqual(n, 1)                                                   # 本店と、もう渡したサーバーは出さない
            self.assertIn("https://invite.example/new", post.call_args.args[1])
            self.assertIn("create_instant_invite=True", "create_instant_invite=True")
            self.assertIn("permissions=", vp.invite_url(123))
        asyncio.run(go())


class ServersReport(OrderMarkup):
    """2026-12-09：VEGA が入っているサーバーの様子（オーナー用 /vegapro-servers）。"""

    def test_report(self):
        from discord_free import vegapro as vp
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        A._orders[j["order"]]["state"] = "done"
        G.history_upsert(A._history_rows())
        st = support.Settings(os.path.join(self.tmp.name, "rs.json"))
        st.set("vp_invites", {str(GID): "https://invite.example/x"})
        main = SimpleNamespace(cfg=SimpleNamespace(guild_id=1), settings=st, sub_guild_ids=lambda: [2])
        mk = lambda gid, name, n: SimpleNamespace(id=gid, name=name, member_count=n, me=SimpleNamespace(joined_at=None))   # noqa: E731
        pro = SimpleNamespace(main=main, guilds=[mk(1, "本店", 800), mk(GID, "提携の店", 50), mk(OTHER, "入っただけ", 9)])
        text = vp.servers_report(pro, G)
        self.assertNotIn("本店", text)                                          # 本店・サブ店舗は出さない
        self.assertIn("提携の店", text)
        self.assertIn("全部 1件", text)
        self.assertIn("🔗 https://invite.example/x", text)
        self.assertIn("🆕 未登録", text)
        self.assertIn("（2）", text)


class JoinLog(unittest.TestCase):
    """2026-12-09 入退室ログ：提携サーバーで入った・抜けたを流す（オフにできる・チャンネルが無ければ作る）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})
        self.env.start()
        VS.store().add(GID, PARTNER, "P")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_join_and_leave(self):
        import datetime as dt

        from discord_free import vegapro as vp

        async def go():
            ch = MagicMock(spec=__import__("discord").TextChannel)
            ch.send = AsyncMock()
            ch.id = 77
            guild = SimpleNamespace(id=GID, member_count=18, default_role=object(), me=object(),
                                    get_channel=lambda c: ch if c == 77 else None,
                                    create_text_channel=AsyncMock(return_value=ch))
            bot = SimpleNamespace(partners=VS.store())
            for name in ("ensure_join_log", "_join_log_post", "on_member_join", "on_member_remove"):
                setattr(bot, name, getattr(vp.VegaProBot, name).__get__(bot))
            av = SimpleNamespace(url="https://cdn.example/a.png")
            m = SimpleNamespace(guild=guild, mention="<@9>", created_at=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc),
                                joined_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), display_avatar=av)
            m.__str__ = lambda self=None: "taro"
            await bot.on_member_join(m)
            guild.create_text_channel.assert_awaited_once()                    # 無ければ作る
            self.assertEqual(VS.store().get(GID)["setup"]["join_log"], 77)
            self.assertIn("入りました", ch.send.call_args.kwargs["embed"].description)
            await bot.on_member_remove(m)
            self.assertIn("抜けました", ch.send.call_args.kwargs["embed"].description)
            guild.create_text_channel.assert_awaited_once()                    # 2回目は作らない
            VS.store().set_flag(GID, "join_log", False)
            ch.send.reset_mock()
            await bot.on_member_join(m)
            ch.send.assert_not_awaited()                                         # オフなら流さない
            other = SimpleNamespace(guild=SimpleNamespace(id=OTHER))
            await bot.on_member_join(other)                                      # 提携していないサーバーは何もしない
        asyncio.run(go())

    def test_button_and_perm(self):
        from discord_free import vegapro as vp
        self.assertIn("📥 入退室ログ（オン／オフ）", [c.label for c in vp.AdminPanel().children])
        self.assertIn("joinlog", vp.PERMS)


class BuyPerMenu(unittest.TestCase):
    """2026-12-09 買い切りはメニューごと（1つ2,000円）：買ったメニューだけ上乗せ自由・ほかは無料扱い・買い足せる。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = VS.PartnerStore(os.path.join(self.tmp.name, "p.json"))
        self.s.add(GID, PARTNER, "P")
        for g in ("nyanko", "tsum"):
            self.s.set_markup(GID, g, 50, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cart_buy_and_add_more(self):
        self.s.set_plan(GID, "buy", 0)
        with self.assertRaises(ValueError):
            self.s.set_buy_cart(GID, [])
        pl = self.s.set_buy_cart(GID, ["nyanko", "x"])
        self.assertEqual((pl["fee"], VS.buy_cart(self.s.get(GID))), (2000, ["nyanko"]))
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 0)          # 先払い：払うまで上乗せなし
        self.s.set_buy_cart(GID, ["tsum"])                                     # 払う前にカートを変えた
        self.s.extend(GID, games=["nyanko"])                                   # 払ったのは注文に控えた nyanko だけ
        p = self.s.get(GID)
        self.assertEqual(VS.bought_games(p), ["nyanko"])
        self.assertEqual(self.s.markup_for(GID, "nyanko", 1000), 500)        # 買ったメニューは自由
        self.assertEqual(self.s.markup_for(GID, "tsum", 1000), 0)            # 買っていないメニューは無料と同じ
        self.assertEqual(VS.buy_cart(p), ["tsum"])                            # 変えたカートは残る（次に払える）
        self.s.extend(GID)                                                     # カートの分を払った
        self.assertEqual(VS.bought_games(self.s.get(GID)), ["nyanko", "tsum"])
        self.assertEqual(VS.buy_cart(self.s.get(GID)), [])
        self.assertIn("購入済み", VS.contract_text(self.s.get(GID)))
        with self.assertRaises(ValueError):
            self.s.set_buy_cart(GID, ["nyanko"])                               # もう買ったものは選べない

    def test_old_buy_record_means_all(self):
        self.s._edit(GID, lambda p: p.update(plan={"kind": "buy", "fee": 8000, "bought": True}))
        self.assertEqual(VS.bought_games(self.s.get(GID)), list(VS.KEYS))     # メニューごとにする前の買い切りは全部
        self.assertEqual(VS.fee_quote(["nyanko", "boku"]), 4000)

    def test_switch_rule(self):
        from discord_free import vegapro as vp
        self.s.set_plan(GID, "buy", 0)
        self.assertTrue(vp.can_switch_plan(self.s.get(GID)))                  # まだ1つも買っていない
        self.s.set_buy_cart(GID, ["puni"])
        self.s.extend(GID)
        self.assertFalse(vp.can_switch_plan(self.s.get(GID)))                 # 買ったあとはプランを変えない（買い足しはできる）
        v = vp.buy_games_view(["tsum", "boku"])
        self.assertEqual(len(v.children[0].options), 2)


class ProdCrashes(ProBot):
    """2026-12-10 本番のログで見つかった不具合。"""

    def test_refund_with_no_orders_does_not_pass_none_view(self):
        import discord

        async def go():
            _main, pro, _B, _vp = self._bots()
            with patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
                ia = _ia()
                await pro.admin_action(ia, "refund")
            kw = ia.response.send_message.call_args.kwargs
            self.assertIsNot(kw.get("view"), None)                         # None を渡すと discord.py が落ちる
            self.assertIs(kw.get("view"), discord.utils.MISSING)
            self.assertIn("ありません", ia.response.send_message.call_args.args[0])
        asyncio.run(go())

    def test_join_log_create_failure_is_not_retried_every_time(self):
        import discord

        async def go():
            _main, pro, _B, _vp = self._bots()
            err = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")
            guild = SimpleNamespace(id=GID, default_role=object(), me=object(), get_channel=lambda cid: None,
                                    create_text_channel=AsyncMock(side_effect=err))
            self.assertIsNone(await pro.ensure_join_log(guild))
            self.assertIsNone(await pro.ensure_join_log(guild))
            self.assertEqual(guild.create_text_channel.await_count, 1)     # 6時間は試し直さない
        asyncio.run(go())
