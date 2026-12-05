"""自宅Macの見張り・バックアップの受け取り（mac_watch.py と /api/mac/*）。"""
import os
import tempfile
import unittest
from unittest.mock import patch

TMP = tempfile.mkdtemp()
os.environ.setdefault("PAYPAY_DATA_DIR", os.path.join(TMP, "paypay"))

import app as A  # noqa: E402
import mac_watch as M  # noqa: E402

TOKEN = "t" * 40


class MacWatch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {"MAC_LINK_TOKEN": TOKEN, "MAC_WATCH_DIR": self.dir,
                                           "MAC_WATCH_BOT_TOKEN": "", "MAC_WATCH_OWNER_IDS": ""})
        self.env.start()
        self.c = A.app.test_client()

    def tearDown(self):
        self.env.stop()

    def test_token_required(self):
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={}).status_code, 404)
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={}, headers={"X-Mac-Token": "x" * 40}).status_code, 404)
        with patch.dict(os.environ, {"MAC_LINK_TOKEN": ""}):                       # 未設定なら使わない
            self.assertEqual(self.c.post("/api/mac/heartbeat", json={}, headers={"X-Mac-Token": ""}).status_code, 404)
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={"bot": "ok"}, headers={"X-Mac-Token": TOKEN}).status_code, 200)

    def test_down_then_recovered_notifies_once_each(self):
        sent = []
        with patch.object(M, "notify_owner", side_effect=lambda t: sent.append(t) or True):
            t = 1_000_000.0
            M.heartbeat({}, now=t)
            self.assertFalse(M.check(now=t + 60))                                   # まだ平気
            self.assertTrue(M.check(now=t + M.MAC_ALERT_AFTER + 1))                 # 止まった → 1回だけ知らせる
            self.assertFalse(M.check(now=t + M.MAC_ALERT_AFTER + 120))
            self.assertTrue(M.heartbeat({}, now=t + 900)["recovered"])               # 復旧 → 知らせる
            self.assertFalse(M.heartbeat({}, now=t + 960)["recovered"])
        self.assertEqual(len(sent), 2)
        self.assertIn("止まっています", sent[0])
        self.assertIn("復旧", sent[1])

    def test_backup_saved_encrypted_only_and_rotated(self):
        h = {"X-Mac-Token": TOKEN}
        self.assertEqual(self.c.post("/api/mac/backup", data=b"plain text", headers=h).status_code, 400)   # 平文は置かない
        for i in range(M.BACKUP_KEEP + 3):
            with patch.object(M.time, "time", return_value=1_000_000 + i):
                M.save_backup(b"gAAAA" + bytes([i % 250]) * 10, now=1_000_000 + i * 2)
        self.assertEqual(len(list((M._dir() / "backups").glob("*.bin"))), M.BACKUP_KEEP)
        r = self.c.get("/api/mac/backup/latest", headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"gAAAA"))
        self.assertEqual(self.c.get("/api/mac/backup/latest").status_code, 404)    # トークンなしでは取れない
        r = self.c.post("/api/mac/backup", data=b"gAAAA" + b"x" * 100, headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(M.state()["backup_size"], 105)


if __name__ == "__main__":
    unittest.main()


class EmergencyHandoff(unittest.TestCase):
    """緊急用ボット：Mac が止まったら起動・戻ったら停止。押した人を覚えて復旧時に DM。作ったチケットは Mac に引き継ぐ。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {"MAC_LINK_TOKEN": TOKEN, "MAC_WATCH_DIR": self.dir,
                                           "MAC_WATCH_BOT_TOKEN": "", "MAC_WATCH_OWNER_IDS": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_start_stop_waiters_handoff(self):
        started, stopped, dms = [], [], []
        with patch.object(M, "_emergency_start", side_effect=lambda: started.append(1)), \
                patch.object(M, "_emergency_stop", side_effect=lambda: stopped.append(1)), \
                patch.object(M, "_emergency_running", return_value=False), \
                patch.object(M, "notify_owner", return_value=True), \
                patch.object(M, "notify_users", side_effect=lambda u, t: dms.append(list(u))), \
                patch.object(M.threading, "Thread", side_effect=lambda target, args, daemon: type("T", (), {"start": lambda s: target(*args)})()):
            snap = {"guild": 1, "owners": [9], "panels": [[10, 11, "nyanko"]], "tickets": {"20": 5}}
            M.heartbeat({"bot": "ok", "snap": snap}, now=1000)
            self.assertEqual(M.state()["snap"]["panels"], [[10, 11, "nyanko"]])
            self.assertTrue(M.check(now=1000 + M.MAC_ALERT_AFTER + 1))
            self.assertEqual(started, [1])                                    # 止まった → 緊急用ボットを起動
            M.add_waiter(7)
            M.add_waiter(7)
            M.add_handoff_ticket(30, 8)
            res = M.heartbeat({}, now=2000)
            self.assertTrue(res["recovered"])
            self.assertEqual(stopped, [1])                                    # 戻った → 先に止める
            self.assertEqual(res["handoff"]["tickets"], [{"channel": 30, "user": 8}])
            self.assertEqual(dms, [[7]])                                      # 押した人に1回だけ DM
            self.assertEqual(M.heartbeat({}, now=2060)["handoff"]["tickets"], [])   # 引き継ぎは1回だけ
        self.assertIsNone(M._clean_snap({"panels": [["x", 1, "a"]]}))           # 形が違う見取り図は受け取らない

    def test_emergency_routing(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import emergency_bot as E
        M.heartbeat({"snap": {"guild": 1, "owners": [9], "panels": [[10, 11, "shop"]], "tickets": {"20": 5}}}, now=1000)
        bot = E.EmergencyBot(M)

        def ia(uid, kind, data, channel_id=0):
            return SimpleNamespace(user=SimpleNamespace(id=uid), type=kind, data=data, channel_id=channel_id,
                                   response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
                                   followup=SimpleNamespace(send=AsyncMock()))

        async def run():
            x = ia(5, E.discord.InteractionType.component, {"custom_id": "free:start:nyanko"})
            await bot._route(x)                                                # ふつうのボタン → メンテ案内＋覚える
            self.assertIn("メンテナンス中", x.response.send_message.await_args.args[0])
            self.assertIn(5, M.state()["waiters"])
            x = ia(5, E.discord.InteractionType.component, {"custom_id": "ticket:open"})
            await bot._route(x)                                                # チケットは作れる
            self.assertIsInstance(x.response.send_modal.await_args.args[0], E.TicketModal)
            x = ia(5, E.discord.InteractionType.application_command, {"name": "emergency"})
            await bot._route(x)                                                # 管理者でなければ管理コマンドは使えない
            self.assertIn("メンテナンス中", x.response.send_message.await_args.args[0])
            x = ia(9, E.discord.InteractionType.application_command, {"name": "emergency"})
            await bot._route(x)
            self.assertIn("緊急用ボット", x.response.send_message.await_args.args[0])
            x = ia(5, E.discord.InteractionType.component, {"custom_id": "emg:red"})
            await bot._route(x)                                                # 管理者用のボタンも、お客さんには案内だけ
            self.assertIn("メンテナンス中", x.response.send_message.await_args.args[0])
            x = ia(9, E.discord.InteractionType.component, {"custom_id": "emg:health"})
            await bot._route(x)                                                # 管理者：止まる前の Mac の状態
            self.assertIn("最後に届いた状態", x.response.send_message.await_args.args[0])
            x = ia(6, E.discord.InteractionType.component, {"custom_id": "ticket:close"}, channel_id=20)
            await bot._route(x)                                                # 他人のチケットは閉じられない
            self.assertIn("本人か管理者", x.response.send_message.await_args.args[0])
        asyncio.run(run())
        self.assertIn("緊急用ボットが動いています", E.emergency_panel_text("11/30 22:00"))
        self.assertIn("🎫", E.maint_text("ticket", "11/30 22:00"))
        self.assertNotIn("🎫", E.maint_text("nyanko", "11/30 22:00"))


class EmergencyOps(EmergencyHandoff):
    def test_admin_basic_ops(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import emergency_bot as E
        M.heartbeat({"snap": {"guild": 1, "owners": [9], "panels": [[10, 11, "shop"]], "tickets": {}}}, now=1000)
        bot = E.EmergencyBot(M)
        bot.tell_owners = AsyncMock()
        self.assertEqual((E.parse_count("５０"), E.parse_count("0"), E.parse_count("101")), (50, 0, 0))
        self.assertEqual((E.parse_minutes("60"), E.parse_minutes("99999")), (60, 0))
        self.assertEqual(E.parse_user("<@123456789012345678>"), 123456789012345678)
        self.assertEqual(E.parse_user("abc"), 0)
        self.assertIn("夜9時", E.maint_text("shop", "12/01 10:00", "復旧は夜9時ごろ"))

        def ia(uid, kind, data):
            return SimpleNamespace(user=SimpleNamespace(id=uid), type=kind, data=data, channel_id=0, channel=None, guild=None,
                                   response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
                                   followup=SimpleNamespace(send=AsyncMock()))

        def modal(uid, cid, **vals):
            return ia(uid, E.discord.InteractionType.modal_submit,
                      {"custom_id": cid, "components": [{"components": [{"custom_id": k, "value": v}]} for k, v in vals.items()]})

        async def run():
            x = ia(9, E.discord.InteractionType.component, {"custom_id": "emg:menu"})
            await bot._route(x)                                                 # 🛟 パネルから操作メニュー
            self.assertEqual(len(x.response.send_message.await_args.kwargs["view"].children), len(E.EmergencyBot.ADMIN_BUTTONS))
            for cid, cls in E.MODALS.items():
                x = ia(9, E.discord.InteractionType.component, {"custom_id": cid})
                await bot._route(x)
                self.assertIsInstance(x.response.send_modal.await_args.args[0], cls)
            x = ia(5, E.discord.InteractionType.component, {"custom_id": "emg:ban"})
            await bot._route(x)                                                 # お客さんには案内だけ
            self.assertIn("メンテナンス中", x.response.send_message.await_args.args[0])
            x = modal(5, "emg:maint:modal", text="悪さ")
            await bot._route(x)
            self.assertEqual(bot.extra, "")                                     # お客さんはメンテ文を変えられない
            bot.repaint_maint = AsyncMock(return_value=3)
            x = modal(9, "emg:maint:modal", text="復旧は夜9時ごろ")
            await bot._route(x)
            self.assertEqual(bot.extra, "復旧は夜9時ごろ")
            bot.tell_owners.assert_awaited()                                    # 操作は管理者に残る
            bot.create_ticket = AsyncMock()
            await bot._route(modal(9, "emg:ticket:modal", subject="件名", body="本文"))
            bot.create_ticket.assert_awaited_once()                             # 管理者もチケットを作れる
            x = modal(9, "emg:ban:modal", user="9", reason="", confirm="BAN")
            await bot._route(x)                                                 # 数字が短い → 断る
            self.assertIn("ユーザーID", x.response.send_message.await_args.args[0])
        asyncio.run(run())


class EmergencyDeals(EmergencyHandoff):
    def test_deals_list_confirm_then_reveal(self):
        """VPS 緊急ボットの 🤝 取引：支払い待ちは「払いましたか？」を挟んでからコードを出す（2026-12-06 レビュー）。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from cryptography.fernet import Fernet

        import deals
        import emergency_bot as E
        with patch.dict(os.environ, {"PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()}), \
             patch.object(deals, "_FILE", os.path.join(self.dir, "deals.json")):
            M.heartbeat({"snap": {"guild": 1, "owners": [9], "panels": [], "tickets": {}}}, now=1000)
            bot = E.EmergencyBot(M)
            bot.tell_owners = AsyncMock()
            d = deals.create()
            deals.seller_submit(d["id"], d["key"], 700, "pp", "EMGCODE")

            def ia(cid):
                return SimpleNamespace(user=SimpleNamespace(id=9), type=E.discord.InteractionType.component,
                                       data={"custom_id": cid}, channel_id=0, channel=None, guild=None,
                                       response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
                                       followup=SimpleNamespace(send=AsyncMock()))

            async def run():
                x = ia("emg:deals")
                await bot._route(x)
                self.assertIn("700円", x.response.send_message.await_args.args[0])
                x = ia(f"emg:deal:paid:{d['id']}")
                await bot._route(x)
                self.assertIn("払いましたか", x.response.send_message.await_args.args[0])   # まず確認
                self.assertEqual(deals.owner_view(d["id"])["state"], "ready")               # まだ払った扱いにしない
                x = ia(f"emg:deal:ok:{d['id']}")
                await bot._route(x)
                self.assertIn("EMGCODE", x.response.send_message.await_args.args[0])
                self.assertEqual(deals.owner_view(d["id"])["state"], "done")
                x = ia(f"emg:deal:paid:{d['id']}")                                          # 受け取り済みは確認なしで再表示
                await bot._route(x)
                self.assertIn("EMGCODE", x.response.send_message.await_args.args[0])
            asyncio.run(run())
