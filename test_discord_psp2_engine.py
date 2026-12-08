"""🎌 プロスピ新エンジンへの橋渡し（psp2_engine.py）のテスト。KONAMI には通信しない（偽エンジンを差し込む）。"""
import asyncio
import os
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _fake_engine(takeover_ok=True, farm_kwargs=None, stop_after=None, realistic_log=False, farm_matches=3,
                 stone_reached=True, stone_energy=5123, until_kwargs=None, calls=None):
    """prospi_client の偽物。farm_pennant の呼ばれ方（安全既定）と引き継ぎの形を確かめる。
    realistic_log=True なら本物の farm と同じ形のログ（match N: result=R …）を farm_matches 試合分出す。
    stone_reached=False なら farm_until_energy は目標未達で返る。calls は呼び出し回数の記録用 dict。"""
    mod = types.ModuleType("prospi_client")
    calls = calls if calls is not None else {}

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
            calls["create"] = calls.get("create", 0) + 1
            return {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                    "trans_cd": "abcd1234", "trans_password": "pw123456", "tutorial_phase": 100, "errors": []}

        @staticmethod
        def farm_until_energy(client, **kw):
            if until_kwargs is not None:
                until_kwargs.update(kw)
            log = kw.get("log") or (lambda *a: None)
            for i in range(5):
                log(f"match {i + 1}: result=1 score=3-0")
            onp = kw.get("on_progress")
            if onp is not None:
                onp({"session": 1, "energy": 3000, "matches": 38, "wins": 20, "losses": 15,
                     "draws": 3, "gift_energy": 100, "target_energy": kw.get("target_energy"),
                     "reached": False, "stopped_reason": ""})
            base = {"matches": 40, "wins": 22, "losses": 15, "draws": 3,
                    "gift_energy": 3000, "sessions": 3}
            if stone_reached:
                return {**base, "reached": True, "energy": stone_energy, "stopped_reason": "reached"}
            return {**base, "reached": False, "energy": 3000, "stopped_reason": "stagnation"}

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
    mod.farm_until_energy = PC.farm_until_energy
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
        self.assertEqual(r["energy"], 5123)                    # 目標（5000）以上まで育成してから渡す
        self.assertEqual((r["trans_cd"], r["trans_password"]), ("abcd1234", "pw123456"))

    async def test_stone_farms_until_target_with_progress(self):
        kw, saved = {}, []
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(until_kwargs=kw)):
            got = []

            async def on_event(kind, payload):
                got.append((kind, payload))

            r = await self.E.create_stone("R10", on_event, on_progress_save=saved.append)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["target_energy"], 5000)            # 育成目標は5000固定
        prog = [p for k, p in got if k == "progress"]
        self.assertTrue(prog)
        for p in prog:                                          # 進捗には energy と target が入る
            self.assertEqual(p["target"], 5000)
            self.assertIn("energy", p)
        self.assertTrue(any(p["energy"] == 3000 for p in prog))
        self.assertTrue(saved)                                  # 経過が保存されている
        self.assertEqual(saved[0]["login_id"], "L9")            # 作った直後に資格情報を控える
        self.assertTrue(any(p.get("energy") == 3000 for p in saved))

    async def test_stone_custom_target(self):
        kw = {}
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(until_kwargs=kw)):
            got = []

            async def on_event(kind, payload):
                got.append((kind, payload))

            r = await self.E.create_stone("R13", on_event, target_energy=3000)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["target_energy"], 3000)            # 指定した目標が farm_until_energy に渡る
        self.assertEqual(r["target"], 3000)
        prog = [p for k, p in got if k == "progress"]
        self.assertTrue(prog)
        for p in prog:                                          # 進捗の target も指定値
            self.assertEqual(p["target"], 3000)

    async def test_stone_pending_reports_custom_target(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(stone_reached=False)):
            r = await self.E.create_stone("R14", target_energy=2000)
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.assertEqual(r["target"], 2000)                     # 未達の戻り値にも目標が入る（DMの文言用）
        self.assertIn("2000", r["error"])

    async def test_stone_out_of_range_target_falls_back_to_default(self):
        kw = {}
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(until_kwargs=kw)):
            r = await self.E.create_stone("R15", target_energy=999)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["target_energy"], 5000)            # 範囲外は既定5000に丸める

    async def test_stone_pending_when_not_reached(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(stone_reached=False)):
            r = await self.E.create_stone("R11")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])                           # 未達は「結果」にせず再開できる形で返す
        self.assertEqual(r["energy"], 3000)

    async def test_stone_resume_uses_saved_creds(self):
        calls = {}
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(calls=calls)):
            saved = {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                     "trans_cd": "abcd1234", "trans_password": "pw123456", "energy": 3000}
            r = await self.E.create_stone("R12", saved=saved)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(calls.get("create", 0), 0)             # 再開時はアカウントを作り直さない
        self.assertEqual(r["energy"], 5123)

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
