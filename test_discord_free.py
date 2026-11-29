"""Discord の無料代行（discord_free.core）のテスト。本物のお店のアプリの /run・/status を通し、実行だけを偽物にする。"""
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

import app as A
from discord_free import core

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class Daily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "d", "discord_free.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_once_per_day_and_give_back(self):
        s = core.DailyStore(self.path)
        self.assertFalse(s.used_today(U1))
        self.assertTrue(s.take(U1))
        self.assertFalse(s.take(U1))                    # 同じ日の2回目は使えない
        self.assertTrue(s.take(U2))                     # 人ごとに数える
        self.assertTrue(core.DailyStore(self.path).used_today(U1))   # 再起動しても残る
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        s.give_back(U1)
        self.assertTrue(s.take(U1))

    def test_next_day_resets(self):
        s = core.DailyStore(self.path)
        with patch.object(core, "today", return_value="2026-01-01"):
            self.assertTrue(s.take(U1))
        with patch.object(core, "today", return_value="2026-01-02"):
            self.assertFalse(s.used_today(U1))
            self.assertTrue(s.take(U1))


class Bodies(unittest.TestCase):
    def test_tsum_guest_create_is_alone_and_new(self):
        b = core.tsum_body("line", ["tsum_coin_max", "tsum_guest_create"], "a@b.jp", "pw")["tsum"]
        self.assertEqual((b["mode"], b["menus"]), ("new", ["tsum_guest_create"]))
        self.assertFalse(core.tsum_needs_login("line", ["tsum_guest_create"]))

    def test_unknown_menus_are_dropped(self):
        self.assertEqual(core.tsum_body("line", ["tsum_coin", "tsum_box"])["tsum"]["menus"], ["tsum_box"])
        self.assertEqual(core.puni_body(["puni_farm", "puni_deck"])["puni"]["menus"], ["puni_deck"])

    def test_puni_solo_is_one_account(self):
        b = core.puni_body(["puni_deck", "puni_account"], "x@y.jp", "pw")["puni"]
        self.assertEqual((b["mode"], b["menus"], b["qty"], b["login"]), ("new", ["puni_account"], {"puni_account": 1}, ""))
        self.assertFalse(core.puni_needs_login(["puni_account"]))
        self.assertTrue(core.puni_needs_login(["puni_deck"]))

    def test_result_text(self):
        t = core.result_text({"result": {"transfer": "abc123", "confirm": "9999"}})
        self.assertIn("abc123", t)
        self.assertIn("9999", t)
        t = core.result_text({"result": {"puni_account": [{"email": "m@x.jp", "password": "p"}]}, "puni": {"lines": ["OK"]}})
        self.assertIn("m@x.jp", t)
        self.assertIn("・OK", t)
        self.assertFalse(core.has_delivery({"result": None}))
        self.assertTrue(core.has_delivery({"result": {"transfer": "a", "confirm": "b"}}))


class ThroughApp(unittest.TestCase):
    """お店の /run を通す。支払いなしモードで、実行（別プロセス）だけ偽物にする。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.launched = []

        def fake_launch(job_id, job, arguments, slot, transfer_key):
            self.launched.append((job.get("mode"), arguments))
            job.update(status="done", finished=A.time.time(), result={"transfer": "NEWCODE", "confirm": "1234"})
            A._set_slot_locked(slot, None)
        self.p = [patch.object(A, "PAYMENTS_ENABLED", False), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._hits, {}, clear=True), patch.object(A, "_launch_job", fake_launch),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_nyanko_runs_free_and_result_reaches_only_owner(self):
        job, err = self.free.start(U1, core.nyanko_body(["猫缶"], [], []))
        self.assertTrue(job, err)
        self.assertNotIn(self.launched[0][0], ("tsum", "puni"))   # にゃんこの実行（mode は新規／引継ぎの区別）
        st = self.free.status(U1, job)
        self.assertEqual(st["status"], "done")
        self.assertIn("NEWCODE", core.result_text(st))
        self.assertIsNone(self.free.status(U2, job))       # 別の人からは見えない

    def test_nyanko_empty_is_rejected(self):
        job, err = self.free.start(U1, core.nyanko_body([], [], []))
        self.assertIsNone(job)
        self.assertIn("項目", err)
        self.assertEqual(self.launched, [])

    def test_tsum_bad_email_is_rejected_by_shop(self):
        job, err = self.free.start(U1, core.tsum_body("line", ["tsum_box"], "09012345678", "pw"))
        self.assertIsNone(job)
        self.assertIn("メールアドレス", err)

    def test_tsum_and_puni_reach_runner(self):
        job, err = self.free.start(U1, core.tsum_body("line", ["tsum_box"], "a@example.com", "pw"))
        self.assertTrue(job, err)
        job, err = self.free.start(U2, core.puni_body(["puni_account"]))
        self.assertTrue(job, err)
        self.assertEqual([m for m, _ in self.launched], ["tsum", "puni"])
        self.assertEqual(self.launched[1][1][0]["qty"], {"puni_account": 1})

    def test_every_offered_menu_passes_shop_validation(self):
        import puni_service
        import tsum_service
        for m in core.TSUM_MENUS:
            menus, _q, err = tsum_service.validate_order([m], {})
            self.assertFalse(err, (m, err))
        for m in core.PUNI_MENUS:
            b = core.puni_body([m])["puni"]
            _menus, _q, _s, err = puni_service.validate_order(b["menus"], b["qty"], b["stages"])
            self.assertFalse(err, (m, err))

    def test_owner_is_unlimited(self):
        self.assertTrue(self.free.unlimited(OWNER))
        self.assertFalse(self.free.unlimited(U1))


if __name__ == "__main__":
    unittest.main()
