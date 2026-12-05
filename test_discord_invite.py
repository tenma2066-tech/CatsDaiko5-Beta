"""🤝 招待キャンペーン（discord_free/invite.py と、ボットの invite_* ）のテスト。"""
import asyncio
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import paypay_gateway as G
from discord_free import invite as I

INVITER, NEW, OTHER = 111111111111111111, 222222222222222222, 333333333333333333
T0 = 1_800_000_000.0


def store(tmp, on=True):
    s = I.Store(os.path.join(tmp, "inv.json"))
    if on:
        s.set_on(True, now=T0)
    return s


class Matching(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_slot_from_uses_increase_and_match(self):
        s = self.s
        s.put_code(INVITER, "abc", 0, now=T0 + 10)
        self.assertEqual(s.poll_update({"abc": 0, "zzz": 9}, now=T0 + 60), 0)   # 追っていないリンクは見ない
        self.assertEqual(s.poll_update({"abc": 1}, now=T0 + 120), 1)
        self.assertIsNone(s.match(NEW, T0 + 30, now=T0 + 200))                  # 枠の時間（60〜120秒）の外
        s.seen(NEW, now=T0 + 200)
        rec = s.match(NEW, T0 + 90, now=T0 + 200)
        self.assertEqual((rec["inviter"], rec["state"]), (INVITER, "waiting"))
        self.assertIsNone(s.match(NEW, T0 + 90, now=T0 + 201))                  # 2回は記録しない
        self.assertIsNone(s.match(OTHER, T0 + 90, now=T0 + 202))                # 枠は使い切った
        again = I.Store(os.path.join(self.tmp.name, "inv.json"))                # 保存される（権限600）
        self.assertEqual(again.link_of(NEW)["inviter"], INVITER)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.tmp.name, "inv.json")).st_mode), 0o600)

    def test_ambiguous_overlap_is_not_linked(self):
        s = self.s
        s.put_code(INVITER, "a", 0, now=T0)
        s.put_code(OTHER, "b", 0, now=T0)
        s.poll_update({"a": 0, "b": 0}, now=T0 + 60)
        s.poll_update({"a": 1, "b": 1}, now=T0 + 120)
        self.assertIsNone(s.match(NEW, T0 + 90, now=T0 + 130))                  # 2人の招待が重なった → 決めない
        self.assertEqual(s.counts()["open_slots"], 2)

    def test_exclusions_self_before_start_rejoin_new_account_prior_orders(self):
        s = self.s
        s.put_code(INVITER, "a", 0, now=T0)
        s.poll_update({"a": 0}, now=T0 + 60)
        s.poll_update({"a": 1}, now=T0 + 120)
        self.assertIsNone(s.match(INVITER, T0 + 90, now=T0 + 130))              # 自分で自分
        self.assertIsNone(s.match(NEW, T0 - 10, now=T0 + 130))                  # 始まる前に入った
        s.seen(NEW, now=T0 - 5000)                                              # 前からボットを使っていた
        self.assertEqual(s.match(NEW, T0 + 90, now=T0 + 130)["state"], "void")
        s.poll_update({"a": 3}, now=T0 + 180)
        self.assertIn("注文", s.match(OTHER, T0 + 150, prior_orders=True, now=T0 + 190)["why"])
        young = int(((T0 + 150 - 86400) * 1000 - I.DISCORD_EPOCH_MS)) << 22     # 1日前に作ったアカウント
        self.assertIn("日未満", s.match(young, T0 + 150, now=T0 + 190)["why"])

    def test_off_and_deleted_link(self):
        s = self.s
        s.put_code(INVITER, "a", 0, now=T0)
        s.set_on(False)
        s.poll_update({"a": 1}, now=T0 + 60)
        self.assertIsNone(s.match(NEW, T0 + 30, now=T0 + 70))                   # お休み中は紐づけない
        s.poll_update({}, now=T0 + 120)                                         # リンクが消された → 作り直せるように
        self.assertIsNone(s.code_of(INVITER))

    def test_manual_cap_and_paid_total(self):
        s = self.s
        with self.assertRaises(ValueError):
            s.link_manual(INVITER, INVITER)
        s.link_manual(NEW, INVITER, now=T0)
        self.assertEqual([u for u, _ in s.waiting()], [NEW])
        s.mark_done(NEW, {"new": "IV-1", "by": "IV-2"}, now=T0 + 10)
        with self.assertRaises(ValueError):
            s.link_manual(NEW, OTHER)
        self.assertEqual(s.inviter_given(INVITER, now=T0 + 20), 1)
        self.assertEqual(s.inviter_given(INVITER, now=T0 + 31 * 86400), 0)    # 30日で数え直し
        orders = [{"state": "done", "amount": 150, "created": T0 + 5}, {"state": "paid", "amount": 60, "created": T0 + 6},
                  {"state": "unpaid", "amount": 999, "created": T0 + 7}, {"state": "done", "amount": 500, "created": T0 - 999}]
        self.assertEqual(I.paid_total(orders, T0), 210)
        self.assertIn("IV-2", I.status_text(s, INVITER))
        self.assertIn("IV-1", I.status_text(s, NEW))
        self.assertIn("実施中", I.admin_text(s))


class Rewards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def _bot(self, orders):
        from discord_free import bot as B
        b = SimpleNamespace(invites=store(self.tmp.name), dm=AsyncMock(return_value=True), notify=AsyncMock(return_value=True),
                            free=SimpleNamespace(recent_orders=lambda uid, n: orders.get(uid, []),
                                                 A=SimpleNamespace(paypay_gateway=G)))
        b.invite_reward_tick = lambda: B.FreeBot.invite_reward_tick(b)
        b._invite_reward_tick = lambda: B.FreeBot._invite_reward_tick(b)
        return b

    def test_coupon_kind_is_10pct_without_minimum(self):
        code, _exp = G.coupon_issue_kind("inv10", 30, "invite:x:new", "t")
        self.assertTrue(code.startswith("IV-"))
        self.assertEqual(G.KUJI_PCT[G.coupon_kind(code)], 10)
        self.assertEqual(G.PCT_LABEL["inv10"], "招待クーポン")

    def test_reward_both_once_and_cap(self):
        orders = {NEW: [{"state": "done", "amount": 150, "created": time.time()}]}
        b = self._bot(orders)
        b.invites.link_manual(NEW, INVITER)
        self.assertEqual(asyncio.run(b.invite_reward_tick()), 0)               # まだ150円
        orders[NEW].append({"state": "done", "amount": 50, "created": time.time()})
        self.assertEqual(asyncio.run(b.invite_reward_tick()), 1)
        rec = b.invites.link_of(NEW)
        self.assertEqual(rec["state"], "done")
        self.assertTrue(rec["coupons"]["new"].startswith("IV-") and rec["coupons"]["by"].startswith("IV-"))
        self.assertEqual({c.args[0] for c in b.dm.await_args_list}, {NEW, INVITER})
        self.assertEqual(asyncio.run(b.invite_reward_tick()), 0)               # 2回は渡さない
        with patch.object(I, "INVITER_MONTH_MAX", 1):                          # 招待した人の上限
            orders[OTHER] = [{"state": "done", "amount": 200, "created": time.time()}]
            b.invites.link_manual(OTHER, INVITER)
            self.assertEqual(asyncio.run(b.invite_reward_tick()), 1)
        self.assertIsNone(b.invites.link_of(OTHER)["coupons"].get("by"))
        self.assertTrue(b.invites.link_of(OTHER)["coupons"]["new"])

    def test_concurrent_ticks_reward_once(self):
        """見張り・クリック・手動から同時に呼ばれても、報酬（DM・クーポン）は1回だけ（2026-12-06 レビュー）。"""
        orders = {NEW: [{"state": "done", "amount": 300, "created": time.time()}]}
        b = self._bot(orders)
        b.invites.link_manual(NEW, INVITER)

        async def both():
            return await asyncio.gather(b.invite_reward_tick(), b.invite_reward_tick(), b.invite_reward_tick())
        got = asyncio.run(both())
        self.assertEqual(sum(got), 1)                                          # 渡したのは1回
        self.assertEqual(b.dm.await_count, 2)                                  # 入った人と招待した人に1通ずつ

    def test_panel_and_registry(self):
        from discord_free import bot as B
        from discord_free import core as C
        from discord_free import opsreg
        self.assertIn("invite", C.PANEL_KINDS)
        self.assertIn("invite", B.SETUP_LABELS)
        self.assertEqual({c.custom_id for c in I.InvitePanel().children},
                         {"invite:mine", "invite:status", "free:mypage", "invite:toggle", "invite:list", "invite:manual"})
        for name in ("invite_set", "invite_list", "invite_link"):
            self.assertIn(name, opsreg.REG)
        s = store(self.tmp.name, on=False)
        self.assertIn("お休み", I.panel_text(s))
        s.set_on(True)
        self.assertIn(f"{I.MIN_YEN}円", I.panel_text(s))


if __name__ == "__main__":
    unittest.main()
