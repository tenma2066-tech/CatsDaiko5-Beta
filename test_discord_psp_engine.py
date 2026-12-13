"""🎌 プロスピ Vロード代行の橋渡し（psp_engine.py）と、ボットのつなぎ込み。KONAMI には通信しない（偽エンジンを差し込む）。"""
import asyncio
import types
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


def _fake_engine(takeover_ok=True, run_raises=False, events=None):
    """psp_client / vroad_runner / storage / device_profiles の偽物をまとめて作る。"""
    psp_client = types.ModuleType("psp_client")
    vroad_runner = types.ModuleType("vroad_runner")
    storage = types.ModuleType("storage")
    device_profiles = types.ModuleType("device_profiles")

    class PspApiError(RuntimeError):
        pass

    class Client:
        def __init__(self, **kw):
            self.kw = kw
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get_system_info(self):
            return {}
        async def takeover_by_password(self, trans_cd, password):
            if takeover_ok:
                return {"ok": True, "login_id": "psa-1", "token": "tok", "preview": {"user_name": "P", "team_id": 4}}
            return {"ok": False, "step": "GetTransitionData", "errors": ["bad"]}
    psp_client.PspClient = Client
    psp_client.PspApiError = PspApiError

    class Account:
        def __init__(self, **kw):
            self.__dict__.update(kw)
    storage.Account = Account

    class Stats:
        matches_done = 2
        won = 2
        lost = 0
        stopped_reason = "ノルマ達成"

    class Status:
        def __init__(self, account=None, store=None):
            self.account, self.store, self.running = account, store, False
            self.on_event = None
            self.stats = Stats()
            self._stopped = False
        def request_stop(self, reason="manual"):
            self._stopped = True

    class Runner:
        def __init__(self, status):
            self.s = status
        async def run(self):
            self.s.running = True
            if run_raises:
                raise RuntimeError("boom")
            for k, p in (events or [("vroad_status", {"rem_cnt": 3}), ("session_end", {"matches": 2, "won": 2})]):
                if self.s.on_event:
                    await self.s.on_event(k, p)
    vroad_runner.VroadStatus = Status
    vroad_runner.VroadRunner = Runner

    device_profiles.pick = lambda: SimpleNamespace(model="Pixel 7", user_agent=lambda: "PSA-Android-x")
    return psp_client, vroad_runner, storage, device_profiles


class Adapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from discord_free import psp_engine as E
        self.E = E
        E._engine = None
        E._jobs.clear()
        self.mods = _fake_engine()
        self.p = patch.object(E, "_load", return_value=self.mods)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    async def test_run_streams_and_summarizes(self):
        got = []
        r = await self.E.run_vroad("R1", "abcd1234", "pw", 10, False, "★ランク", lambda k, p: got.append(k) or asyncio.sleep(0))
        self.assertTrue(r["ok"])
        self.assertEqual(r["stats"]["done"], 2)
        self.assertEqual(r["preview"]["user_name"], "P")
        self.assertIn("session_end", got)
        self.assertFalse(self.E.active("R1"))                        # 終わったら running は下りる

    async def test_takeover_failure(self):
        self.p.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(takeover_ok=False)):
            r = await self.E.run_vroad("R2", "abcd1234", "pw", 10, False, "x", AsyncMock())
        self.p.start()
        self.assertFalse(r["ok"])
        self.assertIn("引き継ぎに失敗", r["error"])

    async def test_run_exception_is_caught(self):
        self.p.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(run_raises=True)):
            r = await self.E.run_vroad("R3", "abcd1234", "pw", 10, False, "x", AsyncMock())
        self.p.start()
        self.assertFalse(r["ok"])
        self.assertIn("周回中にエラー", r["error"])

    async def test_no_double_run(self):
        # 走っているように見せかける
        self.E._jobs["R4"] = SimpleNamespace(running=True)
        r = await self.E.run_vroad("R4", "a", "b", 1, False, "x", AsyncMock())
        self.assertFalse(r["ok"])
        self.assertIn("実行中", r["error"])

    def test_available_and_stop(self):
        with patch.object(self.E, "ENGINE_DIR", "/nonexistent"):
            self.assertFalse(self.E.available())
        self.assertFalse(self.E.stop("nope"))
        st = SimpleNamespace(running=True, request_stop=lambda reason="manual": None)
        self.E._jobs["R5"] = st
        self.assertTrue(self.E.stop("R5"))

    async def test_laps_declared_value_is_validated(self):
        # 申告値（周回数）が数字でなければ例外でなくエラー dict、範囲外は上限に丸めてエンジンへ渡す
        r = await self.E.run_vroad("L1", "abcd1234", "pw", "abc", False, "x", AsyncMock())
        self.assertFalse(r["ok"])
        self.assertIn("周回数", r["error"])
        r = await self.E.run_vroad("L2", "abcd1234", "pw", 10 ** 9, False, "x", AsyncMock())
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.E._jobs["L2"].account.target_laps, 100)   # 上限100でエンジンに渡る
        r = await self.E.run_vroad("L3", "abcd1234", "pw", -5, False, "x", AsyncMock())
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.E._jobs["L3"].account.target_laps, 0)

    async def test_bulk_count_guard(self):
        with patch.object(self.E, "_load_bulk", side_effect=AssertionError("読んではいけない")):
            self.assertEqual(await self.E.run_bulk_create("abc"), [])   # 数字でない個数は例外にせず空で返す


class PspOrderCheck(unittest.TestCase):
    def test_custom_laps_non_numeric_returns_reason(self):
        from discord_free import psp as P
        self.assertIn("周回数", P.check_order("mcustom", "abcd1234", "pw", "abc"))
        self.assertIn("周回数", P.check_order("mcustom", "abcd1234", "pw", None))
        self.assertEqual(P.check_order("mcustom", "abcd1234", "pw", 10), "")


class BotWiring(unittest.IsolatedAsyncioTestCase):
    async def test_psp_run_gated_and_runs(self):
        from discord_free import bot as B, psp_engine as E
        E._jobs.clear()
        bot = SimpleNamespace(psp_creds=SimpleNamespace(get=lambda ref: {"uid": 5, "product": "rank", "laps": 8, "energy": False,
                                                                        "trans_cd": "abcd1234", "password": "pw"}),
                              dm=AsyncMock(return_value=True), notify=AsyncMock(), cfg=SimpleNamespace(owners={9}))
        run = lambda: B.FreeBot.psp_run_vroad(bot, "R1")
        # エンジン無し
        with patch.object(E, "available", return_value=False):
            self.assertIn("入っていません", await run())
        # ある・オフ
        with patch.object(E, "available", return_value=True), patch("discord_free.psp.engine_on", return_value=False):
            self.assertIn("既定オフ", await run())
        # ある・オン → 走る
        async def fake_run(ref, tc, pw, laps, energy, note, on_event):
            await on_event("vroad_status", {"rem_cnt": 3})
            await on_event("session_end", {"matches": 2, "won": 2})
            return {"ok": True, "stats": {"done": 2, "won": 2, "reason": "済"}, "preview": {}}
        with patch.object(E, "available", return_value=True), patch("discord_free.psp.engine_on", return_value=True), \
             patch.object(E, "active", return_value=False), patch.object(E, "run_vroad", side_effect=fake_run):
            msg = await run()
            self.assertIn("始めました", msg)
            await bot._psp_tasks["R1"]                                  # 走り切るまで待つ
        self.assertTrue(any("代行を開始" in c.args[1] for c in bot.dm.await_args_list if len(c.args) > 1))
        bot.notify.assert_awaited()


class AutoRunOnPayment(unittest.IsolatedAsyncioTestCase):
    async def test_psp_announce_autoruns_when_engine_on(self):
        from discord_free import bot as B, psp_engine as E
        settings = {}
        bot = SimpleNamespace(
            settings=SimpleNamespace(get=lambda k, d=None: settings.get(k, d), set=lambda k, v: settings.__setitem__(k, v)),
            _psp_announced=set(), dm=AsyncMock(return_value=True), notify=AsyncMock(), cfg=SimpleNamespace(owners={9}),
            psp_creds=SimpleNamespace(mark_paid=lambda ref: None),   # 入金済みの印（本物は CredStore）
            psp_run_vroad=AsyncMock(return_value="▶️ 始めました（★ランク）"))
        res = {"product": "psp", "product_key": "rank", "laps": 8, "ref": "R9", "energy": False}
        with patch("discord_free.psp.engine_on", return_value=True), patch.object(E, "available", return_value=True):
            await B.FreeBot.psp_announce(bot, "ORD9", res, 5)
        bot.psp_run_vroad.assert_awaited_once_with("R9")                      # 入金確認で自動実行

    async def test_psp_announce_manual_when_engine_off(self):
        from discord_free import bot as B, psp_engine as E
        settings = {}
        bot = SimpleNamespace(
            settings=SimpleNamespace(get=lambda k, d=None: settings.get(k, d), set=lambda k, v: settings.__setitem__(k, v)),
            _psp_announced=set(), dm=AsyncMock(return_value=True), notify=AsyncMock(), cfg=SimpleNamespace(owners={9}),
            psp_creds=SimpleNamespace(mark_paid=lambda ref: None),   # 入金済みの印（本物は CredStore）
            psp_run_vroad=AsyncMock())
        res = {"product": "psp", "product_key": "rank", "laps": 8, "ref": "R9", "energy": False}
        with patch("discord_free.psp.engine_on", return_value=False), patch.object(E, "available", return_value=True):
            await B.FreeBot.psp_announce(bot, "ORD9", res, 5)
        bot.psp_run_vroad.assert_not_awaited()                               # オフなら自動実行しない（手作業）

    async def test_refresh_button_defers(self):
        from discord_free import admin
        calls = {}

        async def fake_run_op(ia, name, args=None, *, defer=None, **kw):
            calls["name"], calls["defer"] = name, defer
        with patch.object(admin, "_run_op", fake_run_op):
            await admin._refresh(SimpleNamespace())
        self.assertEqual(calls["name"], "refresh_all")
        self.assertTrue(calls["defer"])                                      # 先に「考え中」にする（タイムアウト防止）
