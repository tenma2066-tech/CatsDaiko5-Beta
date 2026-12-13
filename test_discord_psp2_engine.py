"""🎌 プロスピ新エンジンへの橋渡し（psp2_engine.py）のテスト。KONAMI には通信しない（偽エンジンを差し込む）。"""
import asyncio
import os
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _fake_engine(takeover_ok=True, farm_kwargs=None, stop_after=None, realistic_log=False, farm_matches=3,
                 stone_reached=True, stone_energy=5123, until_kwargs=None, calls=None,
                 create_password="pw123456", farm_raises=False, login_raises=False, farm_returns_none=False,
                 trial_verified=True, trial_completed=True, trial_counts=None, trial_reason="",
                 trial_raises=False, trial_kwargs=None, trial_energy_used=None):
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
            if login_raises:
                raise RuntimeError("セッション切れ")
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
                    "trans_cd": "abcd1234", "trans_password": create_password, "tutorial_phase": 100, "errors": []}

        @staticmethod
        def farm_until_energy(client, **kw):
            if farm_raises:
                raise RuntimeError("通信が切れました")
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
            if farm_returns_none:
                return None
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

    def farm_trial_items(client, **kw):
        if trial_kwargs is not None:
            trial_kwargs.update(kw)
        if trial_raises:
            raise RuntimeError("通信が切れました")
        log = kw.get("log") or (lambda *a: None)
        for i in range(5):
            log(f"match {i + 1}: result=1 score=3-0")
        counts = trial_counts if trial_counts is not None else {101: 120, 102: 100}
        used = trial_energy_used
        if used is None:
            used = kw.get("energy_budget") or 0
        onp = kw.get("on_progress")
        if onp is not None:
            onp({"matches": 5, "wins": 5, "losses": 0, "draws": 0, "target": kw.get("target"),
                 "counts": dict(counts), "below": 0 if trial_completed else 2,
                 "energy_budget": kw.get("energy_budget"), "energy_used": used,
                 "completed": trial_completed, "stopped_reason": trial_reason})
        return {"completed": trial_completed, "counts": dict(counts),
                "matches": 40, "wins": 30, "losses": 8, "draws": 2,
                "energy_budget": kw.get("energy_budget"), "energy_used": used,
                "below": 0 if trial_completed else 2,
                "target": kw.get("target"), "stopped_reason": trial_reason}

    mod.ProspiClient = PC.ProspiClient
    mod.result_of = PC.result_of
    mod.login_existing = PC.login_existing
    mod.transition_to_device = PC.transition_to_device
    mod.create_account = PC.create_account
    mod.farm_pennant = PC.farm_pennant
    mod.farm_until_energy = PC.farm_until_energy
    mod.farm_trial_items = farm_trial_items
    mod.TRIAL_FINISH_VERIFIED = trial_verified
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
                             self.E.create_stone("G3"),
                             self.E.run_trial("G4", "abcd1234", "pw")):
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

    async def test_stone_reached_but_energy_below_target_is_pending(self):
        # エンジンが reached と言っても、実際のエナジーが目標未満ならお渡ししない（納品前検証）
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(stone_reached=True, stone_energy=3000)):
            r = await self.E.create_stone("V1")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.assertEqual(r["energy"], 3000)

    async def test_create_account_requires_both_codes(self):
        # 引き継ぎパスワードが返らない垢は、ログインできないので成功にしない
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(create_password="")):
            r = await self.E.create_account("V2")
            r2 = await self.E.create_stone("V3")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertFalse(r2["ok"])
        self.assertNotIn("trans_password", r)

    async def test_stone_farm_exception_is_pending_not_failure(self):
        # 育成中の通信エラーは「失敗で確定」ではなく「再開できる育成中」で返る
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(farm_raises=True)):
            saved = []
            r = await self.E.create_stone("V4", on_progress_save=saved.append)
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.assertTrue(saved)   # 作った直後の資格情報は保存されている（再開できる）

    async def test_stone_login_exception_with_saved_creds_is_pending(self):
        # 再開時のログイン失敗（セッション切れ等）も、確定失敗にしない
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(login_raises=True)):
            saved = {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                     "trans_cd": "abcd1234", "trans_password": "pw123456", "energy": 3000}
            r = await self.E.create_stone("V5", saved=saved)
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.assertEqual(r["energy"], 3000)

    async def test_started_event_failure_does_not_wedge_job(self):
        # 開始通知（on_event）が例外でも、ジョブは実行され、「実行中」のまま残らない
        async def bad_event(kind, payload):
            raise RuntimeError("通知が落ちた")

        r = await self.E.run_vroad("V6", "abcd1234", "pw", bad_event)
        self.assertTrue(r["ok"], r)
        self.assertFalse(self.E.active("V6"))
        r = await self.E.run_vroad("V6", "abcd1234", "pw")   # 同じ ref でまた実行できる
        self.assertTrue(r["ok"], r)

    async def test_gate_error_has_already_running_code(self):
        self.E._jobs["V7"] = SimpleNamespace(running=True)
        r = await self.E.run_vroad("V7", "a", "b")
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "already_running")

    async def test_vroad_farm_returning_none_is_error_not_success(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(farm_returns_none=True)):
            r = await self.E.run_vroad("V8", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertIn("結果が返りませんでした", r["error"])
        self.assertFalse(self.E.active("V8"))

    async def test_trial_completes_only_when_all_items_at_target(self):
        kw, saved = {}, []
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_kwargs=kw)):
            got = []

            async def on_event(kind, payload):
                got.append((kind, payload))

            r = await self.E.run_trial("T1", "abcd1234", "pw", on_event, on_progress_save=saved.append)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["target"], 100)                     # 目標は全アイテム100個
        self.assertEqual(kw["energy_budget"], 100)              # 既定予算100をエンジンへ渡す
        self.assertEqual(kw["reward_multi"], 3)                 # 既定は3倍
        self.assertEqual(r["stats"]["kinds"], 2)
        self.assertTrue(saved)                                  # 経過（所持数）が保存されている
        self.assertEqual(saved[0]["counts"], {101: 120, 102: 100})
        prog = [p for k, p in got if k == "progress"]
        self.assertTrue(prog)
        self.assertEqual(prog[0]["target"], 100)
        self.assertFalse(self.E.active("T1"))

    async def test_trial_completed_flag_but_counts_below_target_is_pending(self):
        # エンジンが completed と言っても、所持数の実数が100未満なら完了にしない（納品前検証）
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_counts={101: 120, 102: 99})):
            r = await self.E.run_trial("T2", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.assertEqual(r["counts"][102], 99)

    async def test_trial_not_completed_is_pending(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_completed=False,
                                                                     trial_counts={101: 50, 102: 100},
                                                                     trial_reason="max_time")):
            r = await self.E.run_trial("T3", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])                           # 未達は再開できる形で返す
        self.assertEqual(r["stopped_reason"], "max_time")

    async def test_trial_not_all_open_is_definite_failure(self):
        # 大開放が有効でないのは前提条件の不足：再開しても同じなので理由つきで確定させる
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_completed=False,
                                                                     trial_counts={},
                                                                     trial_reason="not_all_open")):
            r = await self.E.run_trial("T4", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "not_all_open")
        self.assertNotIn("pending", r)
        self.assertIn("大開放", r["error"])

    async def test_trial_budget_exhausted_completes_with_counts(self):
        # 予算使い切りは完了：所持数の実数と使用量（予算以内・残り5未満）で確かめる
        kw, saved = {}, []
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(
                trial_completed=False, trial_counts={101: 80, 102: 60},
                trial_reason="budget_exhausted", trial_energy_used=100, trial_kwargs=kw)):
            r = await self.E.run_trial("TB1", "abcd1234", "pw", energy_budget=100,
                                       on_progress_save=saved.append)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["energy_used"], 100)
        self.assertEqual(r["stats"]["stopped_reason"], "budget_exhausted")
        self.assertEqual(saved[-1]["energy_used"], 100)        # 再開用に使用量が保存される
        self.assertEqual(kw["energy_used"], 0)

    async def test_trial_budget_not_yet_exhausted_is_pending(self):
        # budget_exhausted 申告でも予算が5以上残っていれば完了にしない
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(
                trial_completed=False, trial_counts={101: 80, 102: 60},
                trial_reason="budget_exhausted", trial_energy_used=90)):
            r = await self.E.run_trial("TB2", "abcd1234", "pw", energy_budget=100)
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])

    async def test_trial_resume_passes_used_energy(self):
        kw = {}
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_kwargs=kw)):
            r = await self.E.run_trial("TB3", "abcd1234", "pw", energy_budget=200, energy_used=75)
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["energy_budget"], 200)
        self.assertEqual(kw["energy_used"], 75)                # 予算は再開でリセットされない

    async def test_trial_old_engine_without_budget_is_not_ready(self):
        # エナジー予算対応でない古いエンジンでは予算を守れないため実行しない
        mod = _fake_engine()
        def old_farm(client, target=100, on_progress=None, log=None):
            raise AssertionError("呼ぶな")
        mod.farm_trial_items = old_farm
        self.load.stop()
        with patch.object(self.E, "_load", return_value=mod):
            r = await self.E.run_trial("TB4", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "not_ready")

    async def test_trial_blocked_until_finish_verified(self):
        # 終了形式が未確定のエンジンでは実行しない（実機確定済みエンジンはゲート解除）
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_verified=False)):
            r = await self.E.run_trial("T5", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "not_ready")
        self.assertFalse(self.E.active("T5"))                   # ゲートで止まっても「実行中」は残らない

    async def test_trial_missing_engine_function_is_not_ready(self):
        mod = _fake_engine()
        del mod.farm_trial_items
        self.load.stop()
        with patch.object(self.E, "_load", return_value=mod):
            r = await self.E.run_trial("T6", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "not_ready")

    async def test_trial_transient_error_is_pending(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(trial_raises=True)):
            r = await self.E.run_trial("T7", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])

    async def test_trial_takeover_failure(self):
        self.load.stop()
        with patch.object(self.E, "_load", return_value=_fake_engine(takeover_ok=False)):
            r = await self.E.run_trial("T8", "abcd1234", "pw")
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertIn("引き継ぎ", r["error"])
        self.assertNotIn("pending", r)

    async def test_trial_group_passes_item_ids_and_verifies_subset(self):
        # 系統指定：対象アイテムだけ渡し、対象外が不足でも対象が揃えば完了
        kw = {}
        counts = {10001: 100, 10002: 110, 10003: 100, 10011: 0}   # 印は揃い、剛力は0
        self.load.stop()
        with patch.object(self.E, "_load",
                          return_value=_fake_engine(trial_kwargs=kw, trial_counts=counts)):
            r = await self.E.run_trial("TG1", "abcd1234", "pw", energy_budget=100,
                                       trial_group="shirushi")
        self.load.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(kw["item_ids"], [10001, 10002, 10003])
        self.assertEqual(r["trial_group"], "shirushi")
        self.assertEqual(r["stats"]["kinds"], 3)
        self.assertEqual(set(r["counts"]), {10001, 10002, 10003})
        # 対象が不足なら、対象外が揃っていても完了にしない
        counts2 = {10001: 99, 10002: 100, 10003: 100, 10011: 500}
        self.load.stop()
        with patch.object(self.E, "_load",
                          return_value=_fake_engine(trial_counts=counts2,
                                                    trial_reason="stagnation")):
            r2 = await self.E.run_trial("TG2", "abcd1234", "pw", energy_budget=100,
                                        trial_group="shirushi")
        self.load.start()
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["pending"])
        self.assertEqual(r2["below"], 1)

    async def test_trial_group_old_engine_without_item_ids_is_not_ready(self):
        # 系統指定に対応しないエンジンでは、全部集めてしまわないよう実行しない
        mod = _fake_engine()
        def old_farm(client, target=100, energy_budget=None, energy_used=0,
                     reward_multi=3, on_progress=None, log=None):
            raise AssertionError("呼ぶな")
        mod.farm_trial_items = old_farm
        self.load.stop()
        with patch.object(self.E, "_load", return_value=mod):
            r = await self.E.run_trial("TG3", "abcd1234", "pw", trial_group="mind")
            r_all = await self.E.run_trial("TG4", "abcd1234", "pw", trial_group="all")
        self.load.start()
        self.assertEqual(r["code"], "not_ready")
        self.assertNotEqual(r_all.get("code"), "not_ready")   # 全部なら従来どおり実行できる

    async def test_job_time_limit_cooperative_stop(self):
        # 上限時間を超えたら、ログの区切りで協調停止する（timeoutとして返る）
        import time as _time
        mod = _fake_engine()
        orig_farm = mod.farm_pennant
        def slow_farm(client, **kw):
            log = kw.get("log") or (lambda *a: None)
            for i in range(100):
                _time.sleep(0.02)
                log(f"match {i + 1}: result=1 score=3-0")
            return {"matches": 100, "wins": 100, "losses": 0, "draws": 0, "gift_energy": 0}
        mod.farm_pennant = slow_farm
        events = []
        async def on_event(kind, payload):
            events.append(kind)
        self.load.stop()
        with patch.object(self.E, "_load", return_value=mod):
            r = await self.E.run_vroad("TL1", "abcd1234", "pw", on_event,
                                       time_limit=0.1, timeout_grace=2)
        self.load.start()
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("stopped"))
        self.assertEqual(r.get("reason"), "timeout")
        self.assertIn("timeout", events)          # 管理者通知の材料になるイベントが出る
        self.assertFalse(self.E.active("TL1"))    # 止まったら「実行中」は残らない

    async def test_job_time_limit_grace_expired_keeps_running(self):
        # 猶予を過ぎてもスレッドが終わらなければ timeout で返し、二重実行を防ぐため
        # 「実行中」はスレッドが実際に終わるまで残す（遅れた結果は status で見られる）
        import time as _time
        mod = _fake_engine()
        def hung_farm(client, **kw):
            _time.sleep(0.6)   # ログも進捗も出さない（協調停止の区切りが来ない）
            return {"matches": 1, "wins": 1, "losses": 0, "draws": 0, "gift_energy": 0}
        mod.farm_pennant = hung_farm
        self.load.stop()
        with patch.object(self.E, "_load", return_value=mod):
            r = await self.E.run_vroad("TL2", "abcd1234", "pw",
                                       time_limit=0.05, timeout_grace=0.05)
            self.assertEqual(r.get("code"), "timeout")
            self.assertTrue(self.E.active("TL2"))        # まだ実行中（二重に始められない）
            r2 = await self.E.run_vroad("TL2", "abcd1234", "pw")
            self.assertEqual(r2.get("code"), "already_running")
            await asyncio.sleep(0.8)                      # スレッドが終わるまで待つ
        self.load.start()
        self.assertFalse(self.E.active("TL2"))
        self.assertTrue(self.E.status("TL2")["late_result"]["ok"])

    def test_job_time_limits_are_set_per_menu(self):
        self.assertEqual(set(self.E.JOB_TIME_LIMITS), {"vroad", "account", "stone", "trial"})
        self.assertGreater(self.E.JOB_TIME_LIMITS["trial"], 5 * 3600)   # 大開放5時間を踏まえる
        self.assertLess(self.E.JOB_TIME_LIMITS["account"], self.E.JOB_TIME_LIMITS["vroad"])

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
