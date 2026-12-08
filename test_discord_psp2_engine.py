"""🎌 プロスピ新エンジンへの橋渡し（psp2_engine.py）のテスト。KONAMI には通信しない（偽エンジンを差し込む）。"""
import asyncio
import os
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _fake_engine(takeover_ok=True, farm_kwargs=None, stop_after=None, realistic_log=False, farm_matches=3):
    """prospi_client の偽物。farm_pennant の呼ばれ方（安全既定）と引き継ぎの形を確かめる。
    realistic_log=True なら本物の farm と同じ形のログ（match N: result=R …）を farm_matches 試合分出す。"""
    mod = types.ModuleType("prospi_client")

    class Client:
        def __init__(self, device_unique_id=None, **kw):
            self.device_unique_id = device_unique_id

        @staticmethod
        def result_of(resp):
            return resp.get("result", {}) if isinstance(resp, dict) else {}

        def receive_gifts(self):
            return 200, {"result": {"count": 3, "energy": 25}}

        def get_energy_info(self):
            return 200, {"result": {"energy": 25}}

    class PC:
        ProspiClient = Client

        @staticmethod
        def result_of(resp):
            return resp.get("result", {}) if isinstance(resp, dict) else {}

        @staticmethod
        def login_existing(creds):
            assert creds["login_id"] and creds["token"]
            return Client(device_unique_id=creds["device_unique_id"])

        @staticmethod
        def transition_to_device(trans_cd, password, device_unique_id=None):
            # 実証済みの形（2026-12-08）: TransitionData → unique_cd/new_token で Authorize
            if not takeover_ok:
                raise RuntimeError("引き継ぎに失敗しました")
            assert trans_cd and password
            return Client(device_unique_id=device_unique_id), {
                "login_id": "999-888-777", "token": "NEWTOKEN"}

        @staticmethod
        def create_account(**kw):
            return {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                    "trans_cd": "abcd1234", "trans_password": "pw123456", "tutorial_phase": 100, "errors": []}

        @staticmethod
        def farm_pennant(client, **kw):
            if farm_kwargs is not None:
                farm_kwargs.update(kw)
            log = kw.get("log") or (lambda *a: None)
            for i in range(farm_matches):
                if realistic_log:
                    log(f"match {i + 1}: result=1 score=3-0")
                else:
                    log(f"match {i}")
                if stop_after is not None and i == 0:
                    stop_after()   # テスト側のフック（E.stop を呼ぶ）→ 次の区切りで止まる
            if realistic_log:
                return {"matches": farm_matches, "wins": farm_matches, "losses": 0, "draws": 0,
                        "energy_start": 0, "energy_end": 25, "gift_energy": 0, "stopped_reason": ""}
            return {"matches": 3, "wins": 2, "losses": 1, "draws": 0,
                    "energy_start": 0, "energy_end": 25, "gift_energy": 25, "stopped_reason": ""}

    mod.ProspiClient = PC.ProspiClient
    mod.result_of = PC.result_of
    mod.login_existing = PC.login_existing
    mod.transition_to_device = PC.transition_to_device
    mod.create_account = PC.create_account
    mod.farm_pennant = PC.farm_pennant
    return mod


class Bridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from discord_free import psp2_engine as E
        self.E = E
        E._engine = None
        E._jobs.clear()
        self.env = patch.dict(os.environ, {"PROSPI2_LIVE": "1"})
        self.env.start()
        self.load = patch.object(E, "_load", return_value=_fake_engine())
        self.load.start()

    def tearDown(self):
        self.load.stop()
        self.env.stop()

    async def test_live_gate_blocks_without_env(self):
        self.env.stop()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROSPI2_LIVE", None)
            with patch.object(self.E, "_load", side_effect=AssertionError("エンジンを読んではいけない")):
                for coro in (self.E.run_vroad("G1", "abcd1234", "pw"),
                             self.E.create_account("G2"),
                             self.E.create_stone("G3")):
                    r = await coro
                    self.assertFalse(r["ok"])
                    self.assertEqual(r["code"], "not_live")
        self.env.start()

    async def test_vroad_uses_safe_defaults(self):
        kw = {}
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(farm_kwargs=kw)):
            got = []
            r = await self.E.run_vroad("R1", "abcd1234", "pw", lambda k, p: got.append(k) or asyncio.sleep(0))
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["mode"], "auto")                    # 安全既定に固定（橋渡しから変えられない）
        self.assertEqual(tuple(kw["wait_range"]), (22, 70))
        self.assertEqual(r["stats"]["matches"], 3)
        self.assertIn("started", got)
        self.assertFalse(self.E.active("R1"))                   # 終わったら running は下りる

    async def test_vroad_progress_events(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(realistic_log=True, farm_matches=12)):
            got = []

            async def on_event(kind, payload):
                got.append((kind, payload))

            r = await self.E.run_vroad("R9", "abcd1234", "pw", on_event)
        self.load.start()
        self.assertTrue(r["ok"], r)
        prog = [p for k, p in got if k == "progress"]
        self.assertEqual([p["matches"] for p in prog], [5, 10])   # 5試合ごとに進捗が出る
        self.assertEqual((prog[0]["wins"], prog[1]["wins"]), (5, 10))
        self.assertEqual(prog[0]["gift_energy"], 0)

    async def test_takeover_failure(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(takeover_ok=False)):
            r = await self.E.run_vroad("R2", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertIn("引き継ぎ", r["error"])

    async def test_no_double_run(self):
        self.E._jobs["R3"] = SimpleNamespace(running=True)
        r = await self.E.run_vroad("R3", "a", "b")
        self.assertFalse(r["ok"])
        self.assertIn("実行中", r["error"])

    async def test_stop_aborts_at_match_boundary(self):
        self.load.stop()
        hook = lambda: self.E.stop("R4", "owner")   # noqa: E731  1試合目のあとに停止を要求する
        with patch.object(self.E, "_load", return_value=_fake_engine(stop_after=hook)):
            r = await self.E.run_vroad("R4", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["stopped"])
        self.assertEqual(r["reason"], "owner")

    async def test_create_account_and_stone(self):
        r = await self.E.create_account("R5")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["trans_cd"], r["trans_password"]), ("abcd1234", "pw123456"))
        r = await self.E.create_stone("R6")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["energy"], 25)                      # ギフト回収まで済んだ状態
        self.assertEqual(r["gift_count"], 3)

    async def test_engine_missing(self):
        self.load.stop()
        with patch.object(self.E, "_load", side_effect=RuntimeError("プロスピ新エンジンが入っていません")):
            r = await self.E.create_account("R7")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertIn("入っていません", r["error"])

    def test_available_and_status(self):
        with patch.object(self.E, "ENGINE_DIR", "/nonexistent"):
            self.assertFalse(self.E.available())
        self.assertIsNone(self.E.status("nope"))
        self.assertFalse(self.E.stop("nope"))
        job = self.E._Job("R8", "vroad")
        job.running = True
        self.E._jobs["R8"] = job
        self.assertTrue(self.E.active("R8"))
        self.assertEqual(self.E.status("R8")["kind"], "vroad")
        self.assertTrue(self.E.stop("R8"))
        self.assertTrue(job.stopped)


if __name__ == "__main__":
    unittest.main()
