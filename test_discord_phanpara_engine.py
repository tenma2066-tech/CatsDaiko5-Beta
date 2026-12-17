"""🌀 ファンパレ代行エンジン橋渡し（discord_free/phanpara_engine.py）と
クライアント／ランナーの安全装置のテスト。本物のゲームサーバーには接続しない
（クライアント・ランナーは差し替え、通信はモック輸送で確かめる）。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from discord_free import phanpara_engine as E
from discord_free.phanpara_client import runner as R


class FakeResp:
    def __init__(self, status=200):
        self.status = status


class FakeClient:
    """verify/execute/login/refresh/登録/返却発行の呼び出しを記録する偽クライアント。"""

    def __init__(self, verify_status=200, execute_status=200,
                 refresh_status=200, login_status=200):
        self.calls = []
        self.verify_status = verify_status
        self.execute_status = execute_status
        self.refresh_status = refresh_status
        self.login_status = login_status
        self.last_payload = None
        self.player_id = "pid-1"

    def verify_transfer(self, tid, pw):
        self.calls.append(("verify", tid))
        return FakeResp(self.verify_status)

    def execute_transfer(self, tid, pw):
        self.calls.append(("execute", tid))
        return FakeResp(self.execute_status)

    def login(self):
        self.calls.append(("login",))
        if self.login_status != 200:
            self.last_payload = {"Code": 1021805001, "Message": "Server Error"}
        return FakeResp(self.login_status)

    def refresh(self):
        self.calls.append(("refresh",))
        if self.refresh_status != 200:
            self.last_payload = {"Code": 1021805001, "Message": "Server Error"}
        return FakeResp(self.refresh_status)

    def create_user(self, name):
        self.calls.append(("create_user", name))
        return FakeResp(200)

    def update_password(self, password):
        self.calls.append(("update_password",))
        return FakeResp(200), "RetId123456789"


class FakeRunner:
    """run_menu / tutorial_init を差し替える偽ランナー。"""

    summary = {"balance": 71040, "start_balance": 2650, "level": 11,
               "cleared_seq": 353, "tower_max_floor": 90, "phases": {}}
    raise_exc = None
    tutorial_exc = None
    spent = 240

    def __init__(self, client, masters, **kw):
        self.client = client
        self.currency_spent = kw.get("spent_so_far", 0) + self.spent

    def tutorial_init(self):
        if self.tutorial_exc:
            raise self.tutorial_exc
        return {"step": 900}

    def run_menu(self, menu):
        if self.raise_exc:
            raise self.raise_exc
        return dict(self.summary)


class EngineGateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        (home / "api_key.bin").write_bytes(b"k" * 32)
        (home / "environment_data.json").write_text("{}")
        self.env = patch.dict(os.environ, {"PHANPARA_HOME": str(home)})
        self.env.start()
        FakeRunner.raise_exc = None
        FakeRunner.tutorial_exc = None

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        E._jobs.clear()

    def _patch_engine(self, client):
        return [
            patch.object(E, "_build_client", return_value=client),
            patch("discord_free.phanpara_client.masters.MasterCache.ensure",
                  lambda self, client, log=lambda *a: None: None),
            patch("discord_free.phanpara_client.runner.Runner", FakeRunner),
        ]

    async def test_not_live_gate(self):
        with patch.dict(os.environ, {"PHANPARA_LIVE": ""}):
            r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        self.assertEqual((r["ok"], r["code"]), (False, "not_live"))

    async def test_not_ready_when_materials_missing(self):
        with tempfile.TemporaryDirectory() as empty, \
                patch.dict(os.environ, {"PHANPARA_LIVE": "1", "PHANPARA_HOME": empty}):
            r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        self.assertEqual((r["ok"], r["code"]), (False, "not_ready"))

    async def test_already_running_gate(self):
        job = E._Job("RF1", "full")
        job.running = True
        E._jobs["RF1"] = job
        with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
            r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        self.assertEqual(r["code"], "already_running")

    async def test_verify_failure_never_executes(self):
        client = FakeClient(verify_status=400)
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["code"]), (False, "verify_failed"))
        self.assertEqual([c[0] for c in client.calls], ["verify"])   # Execute しない＝垢は元のまま

    async def test_full_flow_verify_execute_run_return(self):
        client = FakeClient()
        saved = []
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234",
                                      on_progress_save=saved.append)
        finally:
            for p in patches:
                p.stop()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["balance"], 71040)
        self.assertEqual(r["currency_spent"], 240)                    # AP回復の消費を結果に残す
        self.assertEqual(r["return_transfer_id"], "RetId123456789")   # 返却ID発行まで含めて完了
        self.assertEqual([c[0] for c in client.calls],
                         ["verify", "execute", "login", "update_password"])
        self.assertTrue(any(s.get("executed") for s in saved))        # 実行済みフラグを保存

    async def test_resume_skips_verify_and_execute(self):
        client = FakeClient()
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234",
                                      saved={"executed": True, "currency_spent": 80})
        finally:
            for p in patches:
                p.stop()
        self.assertTrue(r["ok"], r)
        self.assertEqual([c[0] for c in client.calls], ["refresh", "update_password"])
        self.assertEqual(r["currency_spent"], 80 + 240)   # 消費は再開しても引き継ぐ

    async def test_resume_version_rejection_is_pending_with_detail(self):
        # v4.1.0 公開時の実例：refresh/login とも HTTP 426。確定失敗にせず、
        # code と理由（ステータス＋ApiError）を結果に残す。
        client = FakeClient(refresh_status=426, login_status=426)
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                with self.assertLogs("discord_free.phanpara_engine", level="WARNING"):
                    r = await E.run_order("RF1", "initial",
                                          saved={"registered": True})
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["code"], r["pending"]),
                         (False, "version_outdated", True))
        self.assertIn("refresh HTTP 426", r["error"])
        self.assertIn("login HTTP 426", r["error"])
        self.assertIn("1021805001", r["error"])
        self.assertEqual([c[0] for c in client.calls], ["refresh", "login"])

    async def test_resume_other_failure_keeps_detail(self):
        client = FakeClient(refresh_status=500, login_status=500)
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234",
                                      saved={"executed": True})
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["pending"]), (False, True))
        self.assertNotIn("code", r)
        self.assertIn("refresh HTTP 500", r["error"])
        self.assertIn("login HTTP 500", r["error"])

    async def test_runner_version_stop_is_pending(self):
        client = FakeClient()
        FakeRunner.raise_exc = R.VersionStop("バージョン拒否 HTTP 426")
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["code"], r["pending"]),
                         (False, "version_outdated", True))

    async def test_restriction_stops_and_returns_account(self):
        client = FakeClient()
        FakeRunner.raise_exc = R.StopAll("制限系応答 HTTP 403")
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "full", "AbCd1234EfGh56", "pw1234")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["code"], r["pending"]), (False, "restriction", False))
        self.assertEqual(r["return_transfer_id"], "RetId123456789")   # 預かり垢は返却できる形に

    async def test_phase_stop_is_pending(self):
        client = FakeClient()
        FakeRunner.raise_exc = R.PhaseStop("クエスト完了が反映されません")
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
                r = await E.run_order("RF1", "story", "AbCd1234EfGh56", "pw1234")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["pending"]), (False, True))

    async def test_initial_register_tutorial_then_full_run(self):
        client = FakeClient()
        saved = []
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1",
                                         "PHANPARA_REGISTER_INTERVAL_SEC": "0"}):
                r = await E.run_order("RF1", "initial", on_progress_save=saved.append)
        finally:
            for p in patches:
                p.stop()
        self.assertTrue(r["ok"], r)
        self.assertEqual([c[0] for c in client.calls],
                         ["create_user", "login", "update_password"])
        self.assertTrue(any(s.get("registered") for s in saved))
        self.assertTrue(any(s.get("tutorial_done") for s in saved))

    async def test_initial_tutorial_failure_is_pending(self):
        client = FakeClient()
        FakeRunner.tutorial_exc = R.PhaseStop("チュートリアルSkipに失敗")
        patches = self._patch_engine(client)
        for p in patches:
            p.start()
        try:
            with patch.dict(os.environ, {"PHANPARA_LIVE": "1",
                                         "PHANPARA_REGISTER_INTERVAL_SEC": "0"}):
                r = await E.run_order("RF1", "initial")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual((r["ok"], r["pending"]), (False, True))   # 再開可能（確定失敗にしない）

    async def test_register_pacing_waits_interval(self):
        # 前回登録から間隔が空いていない間は登録しない（停止指示で抜けられることも確認）
        home = Path(os.environ["PHANPARA_HOME"])
        (home / "register_pace.json").write_text(
            json.dumps({"last_register_at": 9999999999}))
        job = E._Job("RF9", "initial")
        job.request_stop("manual")
        with patch.dict(os.environ, {"PHANPARA_REGISTER_INTERVAL_SEC": "600"}):
            with self.assertRaises(E._StopRequested):
                E._pace_register(job)


class RunnerSafetyTest(unittest.TestCase):
    """ランナーの停止条件・AP消費上限（モック輸送）。"""

    def _runner(self, responses, **kw):
        from discord_free.phanpara_client.transport import MockTransport
        env = SimpleNamespace(api_base_url="https://example.invalid/api",
                              app_version="4.0.0", platform_type=1)
        store = SimpleNamespace(load=lambda: SimpleNamespace(
            player_id="pid-1", access_token="at", master_version=None,
            device_id="dev", sequence_id="seq"))
        client = SimpleNamespace(env=env, store=store, player_id="pid-1",
                                 last_payload=None, master_version="0" * 14,
                                 api_key=None, waf_token=None,
                                 custom_agent="iOS/iPhone", key_style="pascal")
        # 本物のクライアントの _request/_send/decode を使う（輸送だけ差し替え）
        from discord_free.phanpara_client.client import PhanparaClient
        client._request = PhanparaClient._request.__get__(client)
        client._headers = PhanparaClient._headers.__get__(client)
        client._send = PhanparaClient._send.__get__(client)
        client.decode_response = PhanparaClient.decode_response.__get__(client)
        client.transport = MockTransport(responses)
        masters = SimpleNamespace(table=lambda name: [])
        return R.Runner(client, masters, **kw), client

    def _resp(self, status, payload=None):
        from discord_free.phanpara_client.transport import Response
        body = json.dumps(payload).encode() if payload is not None else b""
        return Response(status=status, headers={}, body_bytes=body)

    def test_restriction_code_stops_all(self):
        runner, _c = self._runner([self._resp(400, {"Code": 1000002003, "Message": "ban"})])
        with self.assertRaises(R.StopAll):
            runner.call("GET", "/users/pid-1/suites", "UserSuitesIndex")

    def test_version_rejection_stops_without_retry(self):
        runner, client = self._runner(
            [self._resp(426, {"Code": 1021805001, "Message": "Server Error"})])
        with self.assertRaises(R.VersionStop):
            runner.call("GET", "/users/pid-1/suites", "UserSuitesIndex")
        self.assertEqual(len(client.transport.requests), 1)   # 再試行しても直らない

    def test_captcha_stops_all(self):
        runner, _c = self._runner([self._resp(400, {"Code": 11, "Message": "NeedReCaptcha"})])
        with self.assertRaises(R.StopAll):
            runner.call("GET", "/users/pid-1/suites", "UserSuitesIndex")

    def test_unknown_warning_stops_all(self):
        runner, _c = self._runner([self._resp(205, {"Code": 99, "Message": "warn"})])
        with self.assertRaises(R.StopAll):
            runner.call("GET", "/users/pid-1/suites", "UserSuitesIndex")

    def test_ap_insufficient_returns_to_caller(self):
        runner, _c = self._runner([self._resp(205, {"Code": 25, "Message": "AP"})])
        st, _payload = runner.call("POST", "/x", "Op")
        self.assertEqual(st, 205)   # AP不足は回復フローへ（即停止しない）

    def test_retry_cap_is_one(self):
        runner, client = self._runner([self._resp(500), self._resp(500), self._resp(500)])
        with self.assertRaises(R.PhaseStop):
            runner.call("GET", "/x", "Op")
        self.assertEqual(len(client.transport.requests), 2)   # 初回＋再試行1回まで

    def test_restricted_flag_stops_all(self):
        suites = {"UserParam": {"Restricted": True, "Ap": 10}, "UserItems": []}
        runner, _c = self._runner([self._resp(200, suites)])
        with self.assertRaises(R.StopAll):
            runner.fetch_suites()

    def test_gaiden_creates_missing_state(self):
        # 新規垢は UserMainExtraQuest が None。作成APIで用意してから外伝へ進む。
        suites = {"UserParam": {"Restricted": False, "Ap": 250},
                  "UserItems": [], "UserMainExtraQuest": None,
                  "UserMainExtraQuestAchievements": None}
        runner, client = self._runner([
            self._resp(200, suites),
            self._resp(200, {"UserMainExtraQuest": {"UserMainExtraQuestId": 42}}),
            self._resp(200, suites),
        ])
        runner.masters = SimpleNamespace(table=lambda name: (
            [{"MainExtraQuestId": 1001}] if name == "MainExtraQuestMasters" else []))
        runner.battle_quest = unittest.mock.Mock()
        out = runner.phase_gaiden()
        self.assertEqual(out, {"done": 1})
        create_req = client.transport.requests[1]
        self.assertEqual(create_req.method, "POST")
        self.assertTrue(create_req.url.endswith("/users/pid-1/main-extra-quests"))
        self.assertEqual(create_req.headers["Operation-Id"], "UserMainExtraQuestCreate")
        self.assertIn("/main-extra-quests/42", runner.battle_quest.call_args.args[4])

    def test_tower_creates_missing_state(self):
        # 新規垢は UserTowerState が None。作成APIで用意してから夢幻廻楼へ進む
        # （作成しないと PhaseStop → pending 繰り返しで生産が止まった実例）。
        suites = {"UserParam": {"Restricted": False, "Ap": 250},
                  "UserItems": [], "UserTowerState": None}
        suites_after = dict(suites, UserTowerState={
            "UserTowerStateId": 77, "MaxFloor": 1})
        runner, client = self._runner([
            self._resp(200, suites),
            self._resp(200, {"UserTowerState": {"UserTowerStateId": 77,
                                                "MaxFloor": 0},
                             "UserTowerStages": []}),
            self._resp(200, suites_after),
        ])
        runner.masters = SimpleNamespace(table=lambda name: (
            [{"Floor": 1, "TowerStageId": 1001}]
            if name == "TowerStageMasters" else []))
        runner.ensure_deck = unittest.mock.Mock()
        runner.tower_battle = unittest.mock.Mock()
        out = runner.phase_tower()
        self.assertEqual(out, {"done": 1, "max_floor": 1, "top": 1})
        create_req = client.transport.requests[1]
        self.assertEqual(create_req.method, "POST")
        self.assertTrue(create_req.url.endswith("/users/pid-1/tower-states"))
        self.assertEqual(create_req.headers["Operation-Id"], "UserTowerCreate")
        self.assertEqual(create_req.body, {"PlayerId": "pid-1"})
        runner.tower_battle.assert_called_once_with(1001, 1)

    def test_secret_also_creates_missing_tower_state(self):
        # 秘境も同じ _require_tower_unlocked を通る（状態未作成で止まらない）。
        suites = {"UserParam": {"Restricted": False, "Ap": 250},
                  "UserItems": [], "UserTowerState": None}
        runner, client = self._runner([
            self._resp(200, suites),
            self._resp(200, {"UserTowerState": {"UserTowerStateId": 77,
                                                "MaxFloor": 90},
                             "UserTowerStages": []}),
            self._resp(200, suites),
        ])
        runner.masters = SimpleNamespace(table=lambda name: [])
        out = runner.phase_secret()
        self.assertEqual(out, {"done": 0, "skipped": []})
        self.assertEqual(client.transport.requests[1].headers["Operation-Id"],
                         "UserTowerCreate")

    def test_tower_create_failure_is_phase_stop(self):
        # 作成APIが失敗し、再取得しても状態が無ければ理由付き PhaseStop。
        suites = {"UserParam": {"Restricted": False, "Ap": 250},
                  "UserItems": [], "UserTowerState": None}
        runner, _c = self._runner([
            self._resp(200, suites),
            self._resp(500, {"Code": 1, "Message": "err"}),
            self._resp(200, suites),
        ])
        runner.masters = SimpleNamespace(table=lambda name: (
            [{"Floor": 1, "TowerStageId": 1001}]
            if name == "TowerStageMasters" else []))
        with self.assertRaises(R.PhaseStop) as cm:
            runner.phase_tower()
        self.assertIn("夢幻廻楼の状態を作成できませんでした", str(cm.exception))
        self.assertIn("HTTP 500", str(cm.exception))

    def test_special_missing_state_is_skipped(self):
        # UserSpecialQuest の作成APIは実在しないため、None なら例外にせず
        # 飛ばして後続フェーズを続ける（achievements が None でも落ちない）。
        suites = {"UserParam": {"Restricted": False, "Ap": 250},
                  "UserItems": [], "UserSpecialQuest": None,
                  "UserSpecialQuestAchievements": None}
        runner, client = self._runner([self._resp(200, suites)])
        runner.ensure_deck = unittest.mock.Mock()
        out = runner.phase_special()
        self.assertEqual(out, {"done": 0, "skipped": True, "cleared": 0})
        runner.ensure_deck.assert_not_called()
        self.assertEqual(len(client.transport.requests), 1)   # 推測で叩かない

    def test_ap_spend_cap_blocks_currency_recovery(self):
        # 無料・アイテムなし＋廻珠消費が上限を超える場合は回復を実行しない
        suites = {"UserParam": {"UserParamId": 1, "Ap": 0, "Restricted": False},
                  "UserItems": [{"ItemType": 1512, "ItemId": 1, "Amount": 5000}],
                  "UserDailyCounts": []}
        runner, client = self._runner([])
        runner.suites = suites
        runner.masters = SimpleNamespace(table=lambda name: (
            [{"Times": 1, "Amount": 80}] if name == "ApRequiredCurrencyMasters" else []))
        runner.ap_spend_cap = 100
        runner.currency_spent = 50
        with self.assertRaises(R.PhaseStop):
            runner.recover_ap(5)
        self.assertEqual(client.transport.requests, [])   # 消費リクエストを送っていない


class TutorialInitTest(unittest.TestCase):
    """チュートリアルSkipの正規形（POST・beforeエコー＋after900）と初期プレゼント回収。"""

    def _runner(self, responses):
        helper = RunnerSafetyTest()
        return helper._runner(responses)

    def _resp(self, status, payload=None):
        return RunnerSafetyTest()._resp(status, payload)

    def test_skip_shape_and_initial_presents(self):
        suites_before = {"UserParam": {"Restricted": False, "Ap": 0},
                         "UserItems": [],
                         "UserTutorial": {"UserTutorialId": 7,
                                          "ActivatedTutorial": 10,
                                          "ActivatedFunctionTutorial": 0}}
        suites_after = {"UserParam": {"Restricted": False, "Ap": 0},
                        "UserItems": [{"ItemType": 1512, "ItemId": 1, "Amount": 8150}],
                        "UserTutorial": {"UserTutorialId": 7,
                                         "ActivatedTutorial": 900,
                                         "ActivatedFunctionTutorial": 0}}
        runner, client = self._runner([
            self._resp(200, suites_before),                    # suites
            self._resp(200, {"UserTutorial": suites_after["UserTutorial"]}),  # skip
            self._resp(200, suites_after),                     # suites再取得
            self._resp(200, {"UserPresents": [], "MaxPage": 1}),  # presents一覧（受取済み想定）
            self._resp(200, suites_after),                     # 最終suites
        ])
        out = runner.tutorial_init()
        self.assertEqual(out["step"], 900)
        self.assertEqual(out["balance"], 8150)
        skip_req = client.transport.requests[1]
        self.assertEqual(skip_req.method, "POST")              # PUTではない（404の原因だった）
        self.assertEqual(skip_req.url,
                         "https://example.invalid/api/users/pid-1/tutorials/7/skip")
        self.assertEqual(skip_req.headers["Operation-Id"], "UserTutorialSkip")
        self.assertEqual(skip_req.body["CurrentUserTutorial"]["ActivatedTutorial"], 10)
        self.assertEqual(skip_req.body["UserTutorial"]["ActivatedTutorial"], 900)

    def test_already_complete_skips_skip_call(self):
        suites = {"UserParam": {"Restricted": False, "Ap": 0}, "UserItems": [],
                  "UserTutorial": {"UserTutorialId": 7, "ActivatedTutorial": 900}}
        runner, client = self._runner([
            self._resp(200, suites),
            self._resp(200, {"UserPresents": [], "MaxPage": 1}),
            self._resp(200, suites),
        ])
        out = runner.tutorial_init()
        self.assertEqual(out["step"], 900)
        self.assertEqual(len(client.transport.requests), 3)    # skipは送らない


class ClientShapeTest(unittest.TestCase):
    """登録・返却発行のリクエスト形（モック輸送・平文ボディで確認）。"""

    def _client(self, responses):
        from discord_free.phanpara_client.client import PhanparaClient
        from discord_free.phanpara_client.envdata import EnvironmentData
        from discord_free.phanpara_client.token_store import TokenStore
        from discord_free.phanpara_client.transport import MockTransport
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = EnvironmentData(api_base_url="https://example.invalid/api",
                              master_base_url="https://example.invalid/master",
                              asset_url="", app_version="4.0.0", platform_type=1,
                              asset_version="1", raw={})
        store = TokenStore(Path(tmp.name) / "tokens.json")
        transport = MockTransport(responses)
        return PhanparaClient(env, store, transport=transport), transport, store

    def _resp(self, status, payload):
        from discord_free.phanpara_client.transport import Response
        return Response(status=status, headers={},
                        body_bytes=json.dumps(payload).encode())

    def test_create_user_shape_and_token_save(self):
        import base64
        claims = base64.urlsafe_b64encode(
            json.dumps({"player_id": "pid-9"}).encode()).decode().rstrip("=")
        jwt = f"head.{claims}.sig"
        client, transport, store = self._client([
            self._resp(200, {"AccessToken": jwt, "RefreshToken": "rt-1"})])
        resp = client.create_user("てま")
        self.assertEqual(resp.status, 200)
        req = transport.requests[0]
        self.assertEqual((req.method, req.url),
                         ("POST", "https://example.invalid/api/users"))
        self.assertEqual(req.headers["Operation-Id"], "CreateUser")
        self.assertEqual(req.body["PlatformType"], 1)
        self.assertEqual(req.body["IntegrityToken"], "")   # iOS経路の空値
        self.assertEqual(req.body["Sa"], "")
        self.assertEqual(store.load().player_id, "pid-9")  # JWT の player_id
        self.assertEqual(oct(os.stat(store.path).st_mode & 0o777), "0o600")

    def test_update_password_shape(self):
        client, transport, store = self._client([
            self._resp(200, {"Success": True, "TransferId": "RetId123456789"})])
        store.update_tokens(player_id="pid-9", access_token="at", refresh_token="rt")
        resp, tid = client.update_password("newpw12345")
        self.assertEqual((resp.status, tid), (200, "RetId123456789"))
        req = transport.requests[0]
        self.assertEqual((req.method, req.url),
                         ("PUT", "https://example.invalid/api/users/pid-9/password"))
        self.assertEqual(req.headers["Operation-Id"], "UserPasswordUpdate")
        self.assertEqual(req.body, {"Password": "newpw12345", "PlayerId": "pid-9"})


if __name__ == "__main__":
    unittest.main()
