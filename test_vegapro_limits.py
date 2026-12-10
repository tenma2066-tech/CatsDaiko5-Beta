"""VEGA Pro の画面・フォームが Discord の上限に収まっているか（実機で 400 にならないように）。"""
import asyncio
import time
import unittest

import discord

import vegapro_store as VS
from discord_free import vegapro as vp

GID = "800000000000000001"


def _check_view(t, v, name):
    rows: dict[int, int] = {}
    for it in v.children:
        w = 5 if isinstance(it, discord.ui.Select) else 1
        rows[it.row if it.row is not None else -1] = rows.get(it.row if it.row is not None else -1, 0) + w
        if isinstance(it, discord.ui.Button):
            t.assertLessEqual(len(it.label or ""), 80, f"{name}: ボタンの文字が長い {it.label}")
            if it.custom_id:
                t.assertLessEqual(len(it.custom_id), 100, name)
        if isinstance(it, discord.ui.Select):
            t.assertLessEqual(len(it.options), 25, name)
            t.assertLessEqual(len(it.placeholder or ""), 150, name)
            for o in it.options:
                t.assertLessEqual(len(o.label), 100, f"{name}: {o.label}")
                t.assertLessEqual(len(o.description or ""), 100, name)
    t.assertLessEqual(len(v.children), 25, name)
    for r, n in rows.items():
        if r >= 0:
            t.assertLessEqual(n, 5, f"{name}: {r}段目が多すぎる")
            t.assertLess(r, 5, name)


def _check_modal(t, m, name):
    t.assertLessEqual(len(m.title), 45, f"{name}: 題名が長い {m.title}")
    t.assertLessEqual(len(m.children), 5, f"{name}: 入力が多すぎる")
    for it in m.children:
        t.assertLessEqual(len(it.label), 45, f"{name}: 入力の見出しが長い（{len(it.label)}字）{it.label}")
        t.assertLessEqual(len(it.placeholder or ""), 100, name)
        if it.default:
            t.assertLessEqual(len(it.default), it.max_length or 4000, name)


class Limits(unittest.TestCase):
    def test_views_and_modals(self):
        async def go():
            rows = [{"order": f"o{i}", "created": time.time(), "summary": "にゃんこ" * 30, "amount": 1000, "markup": 10,
                     "state": "done", "shop": "nyanko"} for i in range(40)]
            views = {
                "AdminPanel": vp.AdminPanel(), "InquiryPanel": vp.InquiryPanel(), "PayConnectView": vp.PayConnectView(GID),
                "decide": vp.decide_view(GID), "payout": vp.payout_view(GID, "abcd1234"), "guide": vp.guide_view(0),
                "games": vp.games_view(list(VS.KEYS)), "withdraw": vp.withdraw_view(True), "coupon": vp.coupon_view(),
                "look": vp.look_view(), "buy": vp.buy_games_view(list(VS.KEYS)), "plan": vp.plan_view(True, True, 1500, True),
                "staff": vp.staff_view([]), "owner": vp.owner_view(), "refund": vp.refund_view(rows), "block": vp.block_view(),
                "terms": vp.terms_view(),
            }
            for name, v in views.items():
                _check_view(self, v, name)
            long_look = {"title": "t" * 100, "desc": "d" * 1500, "image": "https://x/" + "a" * 380, "thumb": "https://x/a", "color": 0xff00aa}
            modals = {
                "Apply": vp.ApplyModal(), "Markup": vp.MarkupModal({}), "Withdraw": vp.WithdrawModal(), "Coupon": vp.CouponModal(),
                "CouponDelete": vp.CouponDeleteModal(), "Inquiry": vp.InquiryModal(), "Plan": vp.PlanModal(), "Suspend": vp.SuspendModal(),
                "Floor": vp.FloorModal({}), "Refund": vp.RefundModal("o1"), "Close": vp.CloseModal(), "Notice": vp.NoticeModal(),
                "PayConnect": vp.PayConnectModal(GID), "PaySms": vp.PaySmsModal(GID),
            }
            for k in VS.KEYS:
                modals[f"Look-{k}"] = vp.LookModal(k, long_look)
            for name, m in modals.items():
                _check_modal(self, m, name)
        asyncio.run(go())

    def test_texts_fit_in_a_message(self):
        p = {"name": "あ" * 60, "owner": 1, "active": True, "staff": [str(10**17 + i) for i in range(10)],
             "plan": {"kind": "buy", "games": list(VS.KEYS)}, "markup": {k: {"pct": 100, "yen": 5000} for k in VS.KEYS},
             "looks": {k: {"title": "t" * 100, "desc": "d" * 1500} for k in VS.KEYS},
             "audit": [{"at": time.time(), "uid": 1, "role": "partner", "action": "markup", "detail": "x" * 200}] * 300}
        e = {"total": 10**7, "count": 9999, "waiting": 10**6, "paid_out": 10**7, "requested": 0, "due": -999999, "referral": 1000,
             "request": None, "can_withdraw": False}
        for text in (vp.status_text(p, e), vp.audit_text(p), vp.pay_connect_text(p, type("G", (), {"mobile_saved": staticmethod(lambda a: True)}), GID),
                     vp.PIXEL_NOTICE, VS.LEND_TERMS):
            self.assertLessEqual(len(text), 2000, text[:80])
        for k in VS.KEYS:
            content, embed, _v = vp.panel_message(k, True, p)
            self.assertLessEqual(len(content), 2000)
            self.assertLessEqual(len(embed.description or ""), 4096)


if __name__ == "__main__":
    unittest.main()
