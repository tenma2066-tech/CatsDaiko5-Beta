"""ツムツム代行のテスト（ゲーム・LINE・PayPay への通信はすべてモック）。

ここで確かめること：
- メニューの検査（数量の範囲・同時に選べない組み合わせ・実行順）
- 料金が画面とサーバーで一致すること（画面はサーバーの値を出しているだけ）
- 1回の注文の実行（メール／引き継ぎ番号／新規ゲスト。引き継ぎ情報の発行まで）
- 注文の保存・読み込み（アカウント情報の形が崩れないこと）
- 画像認証（CAPTCHA）の受け渡し
"""
import json
import os
import types
import unittest
from unittest.mock import patch

import requests

import app as A
import site_config
import paypay_gateway as G
import pricing
import tsum_service as T


def fake_core(**overrides):
    """tsum_engine の代わり。呼ばれた内容を記録して、決めた結果を返す。"""
    calls = []

    def forge_sync(**kw):
        calls.append(("forge_sync", kw))
        return {"retcode": 0}, "コイン: 0 → 100 ( +100 )\n完了しました。\nまたのご利用をお待ちしております。"

    def headless_session_direct(login_id, password, **kw):
        calls.append(("login", login_id))
        return {"userid": "12345678", "hash": "h" * 8, "checkval": "cv", "userToken": "ut"}

    def guest_takeover(migration_id, password, proxies=None):
        calls.append(("takeover", migration_id))
        return {"userid": "87654321", "hash": "h", "checkval": "cv", "userToken": "ut", "uuid": "u"}, None

    def guest_create(proxies=None, on_step=None):
        calls.append(("create", None))
        return {"userid": "11112222", "hash": "h", "checkval": "cv", "userToken": "ut", "uuid": "u"}, None

    def guest_issue_transfer(sess, proxies=None, migration_id=None):
        calls.append(("issue", sess.get("userid")))
        return "ab12cd34", "pw-9999"

    core = types.SimpleNamespace(
        calls=calls,
        requests=requests,
        MAX_PRESETS={"score_max": ("score", 2_147_483_647), "level_max": ("exp", 100_000_000),
                     "coin_max": ("coin", 200_000_000), "medal_max": ("medal", 100_000_000)},
        DEBUG_HOOK=None,
        forge_sync=forge_sync,
        Forge=lambda **kw: types.SimpleNamespace(get_public_key=lambda: "pub"),
        describe_login_failure=lambda raw: "ログインできませんでした",
        _dbg=lambda *a, **k: None,
        tsum_login=types.SimpleNamespace(headless_session_direct=headless_session_direct),
        tsum_guest=types.SimpleNamespace(guest_takeover=guest_takeover, guest_create=guest_create,
                                         guest_issue_transfer=guest_issue_transfer,
                                         mark_pending_done=lambda *a, **k: None),
        _unique_game_proxy=lambda: None,
        _game_api_proxy=lambda proxy: None,
        _proxies_dict=lambda proxy: None,
        _save_guest_transfer=lambda *a: None,
        _save_orphan_guest=lambda *a: None,
    )
    for key, value in overrides.items():
        setattr(core, key, value)
    return core


class Menus(unittest.TestCase):
    def test_sort_is_execution_order(self):
        # コイン → ツムレベル → ガチャ → スコア → メダル → レベル の順（ガチャはコインを使う）
        picked = ["tsum_level_max", "tsum_box", "tsum_coin", "tsum_medal", "tsum_tsum_lv"]
        self.assertEqual(T.sort_menus(picked),
                         ["tsum_coin", "tsum_tsum_lv", "tsum_box", "tsum_medal", "tsum_level_max"])

    def test_unknown_menu_is_dropped(self):
        self.assertEqual(T.sort_menus(["tsum_coin", "../etc/passwd", "nyanko"]), ["tsum_coin"])

    def test_no_menu(self):
        self.assertIn("メニューを選んで", T.validate_order([], {})[2])

    def test_value_required(self):
        self.assertIn("数量を入力", T.validate_order(["tsum_coin"], {})[2])
        self.assertIn("整数", T.validate_order(["tsum_coin"], {"tsum_coin": "１0０"})[2])
        self.assertIn("整数", T.validate_order(["tsum_coin"], {"tsum_coin": "-5"})[2])

    def test_value_limits(self):
        self.assertIn("範囲", T.validate_order(["tsum_coin"], {"tsum_coin": "200000001"})[2])
        self.assertIn("範囲", T.validate_order(["tsum_medal"], {"tsum_medal": "450001"})[2])          # 上限45万枚
        self.assertIn("範囲", T.validate_order(["tsum_medal"], {"tsum_medal": "0"})[2])
        menus, qty, err = T.validate_order(["tsum_coin"], {"tsum_coin": "200000000"})
        self.assertEqual((menus, qty, err), (["tsum_coin"], {"tsum_coin": 200_000_000}, ""))

    def test_preset_menu_needs_no_value(self):
        self.assertEqual(T.validate_order(["tsum_coin_max"], {}), (["tsum_coin_max"], {}, ""))

    def test_guest_create_is_solo(self):
        self.assertIn("同時に選べません", T.validate_order(["tsum_guest_create", "tsum_coin"], {"tsum_coin": "1"})[2])
        self.assertEqual(T.validate_order(["tsum_guest_create"], {})[0], ["tsum_guest_create"])

    def test_account_check(self):
        self.assertIn("入力方法", T.check_account("x", "a", "b"))
        self.assertEqual(T.check_account("new", "", ""), "")
        self.assertIn("メールアドレスとパスワード", T.check_account("line", "", ""))
        self.assertIn("引き継ぎ番号とパスワード", T.check_account("guest", "", ""))
        self.assertIn("電話番号ではログインできません", T.check_account("line", "09012345678", "pw"))
        self.assertEqual(T.check_account("line", "a@example.com", "pw"), "")
        self.assertEqual(T.check_account("guest", "ab12cd34", "pw"), "")


class Prices(unittest.TestCase):
    def test_amount_is_sum_of_menu_prices(self):
        amount, rows = pricing.compute_tsum_amount(["tsum_box", "tsum_coin"], {"tsum_coin": 100})
        self.assertEqual(amount, pricing.PRICES["tsum_coin"] + pricing.PRICES["tsum_box"])
        self.assertEqual([r[1] for r in rows], [1, 1])

    def test_quantity_does_not_change_amount(self):
        a1, _ = pricing.compute_tsum_amount(["tsum_coin"], {"tsum_coin": 1})
        a2, _ = pricing.compute_tsum_amount(["tsum_coin"], {"tsum_coin": 200_000_000})
        self.assertEqual(a1, a2)

    def test_every_menu_has_a_price(self):
        for key, menu in T.MENUS.items():
            self.assertIn(menu["price"], pricing.PRICES, key)
            self.assertIn(menu["price"], pricing.PRICE_LABELS, key)

    def test_page_shows_the_same_amount_as_the_server(self):
        """画面の金額はサーバーが埋め込んだ値。1メニューずつ、画面とサーバーが一致することを確かめる。"""
        client = A.app.test_client()
        page = client.get("/tsum").get_data(as_text=True)
        for key, menu in T.MENUS.items():
            amount, _ = pricing.compute_tsum_amount([key], {})
            self.assertEqual(amount, pricing.PRICES[menu["price"]], key)
            self.assertIn(f'<b>{menu["label"]} <em>{amount}円</em></b>', page)


class RunOrder(unittest.TestCase):
    def setUp(self):
        self.core = fake_core()
        self.p = patch.object(T, "_core", self.core)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_line_mode_runs_without_issuing_a_transfer(self):
        out = T.run_order("line", "a@example.com", "pw", ["tsum_coin"], {"tsum_coin": 100})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["done"], 1)
        self.assertFalse(out["moved"])
        self.assertIsNone(out["transfer"])
        self.assertIn("■ コイン指定：完了", out["lines"])
        self.assertEqual([c for c in self.core.calls if c[0] == "issue"], [])

    def test_menus_run_in_execution_order_with_one_login(self):
        out = T.run_order("line", "a@example.com", "pw",
                          ["tsum_box", "tsum_coin"], {"tsum_coin": 50})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["done"], 2)
        logins = [c for c in self.core.calls if c[0] == "login"]
        self.assertEqual(len(logins), 1)
        sent = [c[1] for c in self.core.calls if c[0] == "forge_sync"]
        self.assertEqual([("coin" in k) for k in sent], [True, False])
        self.assertEqual(sent[1]["box"], T.DEFAULT_SELECT_BOX_ID)

    def test_preset_values(self):
        T.run_order("line", "a@example.com", "pw", ["tsum_coin_max", "tsum_score_max", "tsum_level_max"], {})
        sent = [c[1] for c in self.core.calls if c[0] == "forge_sync"]
        self.assertEqual(sent[0]["coin"], 200_000_000)
        self.assertEqual(sent[1]["score"], 2_147_483_647)
        self.assertEqual(sent[2]["exp"], 100_000_000)

    def test_tsum_level_uses_the_set_mytsum(self):
        T.run_order("line", "a@example.com", "pw", ["tsum_tsum_lv"], {})
        sent = [c[1] for c in self.core.calls if c[0] == "forge_sync"][0]
        self.assertEqual(sent["tsum_lv"], T.MYTSUM_AUTO)

    def test_guest_mode_issues_a_new_transfer(self):
        out = T.run_order("guest", "old12345", "pw", ["tsum_coin"], {"tsum_coin": 100})
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["moved"])
        self.assertEqual((out["transfer"], out["confirm"]), ("ab12cd34", "pw-9999"))

    def test_guest_mode_issues_a_transfer_even_when_the_run_fails(self):
        self.core.forge_sync = lambda **kw: (None, "ハートが足りないため中断しました")
        out = T.run_order("guest", "old12345", "pw", ["tsum_coin"], {"tsum_coin": 100})
        self.assertFalse(out["ok"])
        self.assertIn("ハート", out["error"])
        self.assertEqual(out["transfer"], "ab12cd34")   # アカウントはこちらに移っているので必ず返す

    def test_banned_guest_account_stops_and_still_returns_a_transfer(self):
        self.core.tsum_guest.guest_takeover = lambda mid, pw, proxies=None: (
            {"userid": "9", "banned": True, "ban_msg": "不正利用", "uuid": "u"}, None)
        out = T.run_order("guest", "old12345", "pw", ["tsum_coin"], {"tsum_coin": 100})
        self.assertFalse(out["ok"])
        self.assertIn("利用停止", out["error"])
        self.assertEqual(out["transfer"], "ab12cd34")

    def test_takeover_failure_returns_the_reason(self):
        self.core.tsum_guest.guest_takeover = lambda mid, pw, proxies=None: (None, "番号かパスワードが違います")
        out = T.run_order("guest", "old12345", "pw", ["tsum_coin"], {"tsum_coin": 100})
        self.assertFalse(out["ok"])
        self.assertIn("違います", out["error"])
        self.assertIsNone(out["transfer"])
        self.assertFalse(out["moved"])

    def test_guest_create(self):
        out = T.run_order("new", "", "", ["tsum_guest_create"], {})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["transfer"], "ab12cd34")
        self.assertEqual([c for c in self.core.calls if c[0] == "forge_sync"], [])

    def test_login_failure_is_reported_without_credentials(self):
        self.core.tsum_login.headless_session_direct = lambda *a, **k: None
        out = T.run_order("line", "a@example.com", "secret-pw", ["tsum_coin"], {"tsum_coin": 1})
        self.assertFalse(out["ok"])
        self.assertNotIn("secret-pw", out["error"])
        self.assertNotIn("a@example.com", out["error"])

    def test_network_error_during_login_is_retried_then_reported(self):
        tries = []

        def boom(*a, **k):
            tries.append(1)
            raise requests.exceptions.ConnectionError("down")

        self.core.tsum_login.headless_session_direct = boom
        out = T.run_order("line", "a@example.com", "pw", ["tsum_coin"], {"tsum_coin": 1})
        self.assertFalse(out["ok"])
        self.assertEqual(len(tries), 3)
        self.assertIn("接続が不安定", out["error"])

    def test_captcha_block_without_ip_rotation_is_not_retried(self):
        # 回線（送信元IP）を変えられない構成では、画像認証で弾かれても叩き直さない。
        # 同じ固定IPで繰り返しても結果は変わらず、認証の繰り返しでアカウントに負荷をかけるだけ。
        tries = []

        def login(login_id, password, **kw):
            tries.append(1)
            kw["error_box"]["error"] = "CAPTCHAが正しくないか、LINE側がもう一度画像CAPTCHAを要求しました。"
            return None

        self.core.tsum_login.headless_session_direct = login   # 既定の _unique_game_proxy は None（固定IP）
        out = T.run_order("line", "a@example.com", "pw", ["tsum_coin"], {"tsum_coin": 1})
        self.assertFalse(out["ok"])
        self.assertEqual(len(tries), 1)
        # 利用者に実行できない・根拠のない案内を出さない
        self.assertNotIn("VPN", out["error"])
        self.assertNotIn("20〜30分", out["error"])
        self.assertNotIn("一時的に制限", out["error"])
        self.assertIn("お問い合わせ", out["error"])

    def test_captcha_block_with_ip_rotation_is_retried_on_fresh_circuit(self):
        # SOCKS プロキシ設定時は、画像認証で弾かれたら別IP（別回線）でやり直す。
        self.core._unique_game_proxy = lambda: "socks5h://ident:ident@127.0.0.1:9050"
        tries = []

        def login(login_id, password, **kw):
            tries.append(1)
            kw["error_box"]["error"] = "CAPTCHAが正しくないか、LINE側がもう一度画像CAPTCHAを要求しました。"
            return None

        self.core.tsum_login.headless_session_direct = login
        out = T.run_order("line", "a@example.com", "pw", ["tsum_coin"], {"tsum_coin": 1})
        self.assertFalse(out["ok"])
        self.assertEqual(len(tries), 3)

    def test_captcha_answer_is_passed_to_the_engine(self):
        seen = {}

        def login(login_id, password, **kw):
            seen["text"] = kw["captcha_solver"](b"PNGDATA")
            return {"userid": "1", "hash": "h", "checkval": "c", "userToken": "t"}

        self.core.tsum_login.headless_session_direct = login
        out = T.run_order("line", "a@example.com", "pw", ["tsum_coin"], {"tsum_coin": 1},
                          captcha=lambda img: "AB12")
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen["text"], "AB12")

    def test_progress_and_log_never_contain_the_password(self):
        seen = []
        T.run_order("line", "a@example.com", "secret-pw", ["tsum_coin"], {"tsum_coin": 1},
                    progress=lambda step, text: seen.append(text), log=seen.append)
        self.assertTrue(seen)
        self.assertFalse([s for s in seen if "secret-pw" in s or "a@example.com" in s])


class LoginFailureMessages(unittest.TestCase):
    """ログイン失敗の表示（describe_login_failure）。外部通信はしない。

    画像取得失敗・回答未受信・回答送信後の失敗を、それぞれ別の文言で出す。
    根拠のない「LINE側の一時制限」「20〜30分」は出さない。
    """
    @staticmethod
    def _describe():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_core
        return tsum_core.describe_login_failure

    def test_three_captcha_cases_are_distinct_and_without_speculation(self):
        describe = self._describe()
        # tsum_engine/line_password_login.py が実際に返す生の失敗理由（確認できた事実）
        image_fetch = describe("CAPTCHA画像の取得に失敗しました（通信エラー: ConnectionError: x）。もう一度お試しください。")
        no_answer = describe("CAPTCHAが入力されませんでした。")
        after_submit = describe("CAPTCHAが正しくないか、LINE側がもう一度画像CAPTCHAを要求しました。")

        self.assertIn("画像を取得できませんでした", image_fetch)
        self.assertIn("入力されなかった", no_answer)
        self.assertIn("合っていなかった", after_submit)
        self.assertEqual(len({image_fetch, no_answer, after_submit}), 3)   # 3件とも別の文言

        for msg in (image_fetch, no_answer, after_submit):
            self.assertNotIn("20〜30分", msg)
            self.assertNotIn("一時的に制限", msg)
            self.assertNotIn("制限が延びる", msg)
            self.assertNotIn("繰り返し出て", msg)
            # 診断用の内部文字列（例外名など）を画面に出さない
            self.assertNotIn("ConnectionError", msg)

    def test_game_side_failure_is_not_shown_as_wrong_password(self):
        # LINE 認証は成功したがゲーム(ツムツム)側のログインで失敗したケース。
        # LINE に「ログインしました」が届いているので、資格情報エラーと誤表示しない。
        describe = self._describe()
        m = describe("ゲーム（ツムツム）側のログインに失敗しました（コード 201）。")
        self.assertNotIn("メールアドレスかパスワード", m)
        self.assertIn("ゲーム", m)
        self.assertIn("201", m)   # 実際のコードを見せて切り分けできるようにする

    def test_recaptcha_and_other_reasons_unchanged(self):
        describe = self._describe()
        self.assertIn("reCAPTCHA", describe("CAPTCHA送信後にreCAPTCHAへ切り替わりました。別IPに変えてください。"))
        # 画像認証以外の分類はこれまで通り
        self.assertIn("PIN", describe("PIN認証がタイムアウト/未承認でした。"))
        self.assertIn("メールアドレスかパスワード", describe("アカウント情報が違う（errorCode=445）"))
        self.assertIn("BAN", describe("アカウントが停止されています（retCode=29）"))


class MyTsumSelect(unittest.TestCase):
    """ツムレベルMAX（セット中マイツム）のツム選択。通信はしない。
    セット中(setflg)が無くても、所持しているツムから選べること。"""
    @staticmethod
    def _core():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_core
        return tsum_core

    def test_prefers_set_mytsum(self):
        c = self._core()
        fake = types.SimpleNamespace(get_info=lambda: {
            "retcode": 0, "userinfo": {},
            "tsuminfo": [{"tsumid": 5, "lv": 10}, {"tsumid": 1009, "lv": 45, "setflg": 1}]})
        cands, info, err = c.select_play_tsumids(fake)
        self.assertIsNone(err)
        self.assertEqual(cands[0], 1009)   # セット中を先頭に

    def test_falls_back_to_owned_when_none_is_set(self):
        c = self._core()
        # どれも setflg なし。所持(lv>0)のツムから選べること（前回の「タイトルに戻ります」で
        # ホームが解除されていても「マイツム見つかりません」で止まらない）。
        fake = types.SimpleNamespace(get_info=lambda: {
            "retcode": 0, "userinfo": {},
            "tsuminfo": [{"tsumid": 5, "lv": 0}, {"tsumid": 1009, "lv": 45}]})
        cands, info, err = c.select_play_tsumids(fake)
        self.assertIsNone(err)
        self.assertIn(1009, cands)

    def test_errors_only_when_nothing_is_owned(self):
        c = self._core()
        fake = types.SimpleNamespace(get_info=lambda: {
            "retcode": 0, "userinfo": {}, "tsuminfo": [{"tsumid": 5, "lv": 0}]})
        cands, info, err = c.select_play_tsumids(fake)
        self.assertFalse(cands)
        self.assertTrue(err)


class LevelMaxCoins(unittest.TestCase):
    """ツムレベルMAX はコインを使う。メニュー価格に関わらず必要枚数を自動補充する。通信はしない。"""
    @staticmethod
    def _core():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_core
        return tsum_core

    def test_level_max_forces_coin_autofill_even_when_coins_are_paid(self):
        c = self._core()
        c.CONFIG["menu_prices"] = {"coin": 50}   # コインメニューは有料 → is_coin_free()=False
        try:
            self.assertFalse(c.is_coin_free())
            rec = {}

            class FakeForge:
                def resources(self, info=None):
                    return {"bcoin": 1_000_000}
                def get_info(self):
                    return {"retcode": 0, "userinfo": {}, "tsuminfo": [{"tsumid": 1024, "lv": 10}]}
                def max_tsum_level(self, tid, **kw):
                    rec["auto_fill"] = kw.get("auto_fill_coins")
                    rec["tid"] = tid
                    return {"status": "done", "lv": 50}

            res, msg = c.forge_sync(tsum_lv=1024, sess={"userid": "1"}, f=FakeForge())
            self.assertTrue(rec["auto_fill"])   # 価格が有料でもレベルMAXは強制ON
            self.assertEqual(rec["tid"], 1024)
            self.assertIn("レベルMAX", msg)
        finally:
            c.CONFIG.pop("menu_prices", None)


class NewMenus(unittest.TestCase):
    """追加メニュー（メダルMAX・指定ツム・全ツム）の配線。通信はしない。"""
    @staticmethod
    def _core():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_core
        return tsum_core

    def test_menus_and_prices_present(self):
        import pricing
        for key in ("tsum_medal_max", "tsum_tsum_lv_pick", "tsum_all_lv"):
            self.assertIn(key, T.MENUS)
            self.assertIn(T.MENUS[key]["price"], pricing.PRICES)
        # メダルMAX・全ツムは数量なし（プリセット）、指定ツムは数量（ツムID）あり
        self.assertNotIn("value", T.MENUS["tsum_medal_max"])
        self.assertNotIn("value", T.MENUS["tsum_all_lv"])
        self.assertIn("value", T.MENUS["tsum_tsum_lv_pick"])

    def test_forge_kwargs_mapping(self):
        with patch.object(T, "_core", fake_core()):
            self.assertEqual(T._forge_kwargs("tsum_medal_max", {}), {"medal": 450_000})          # ゲームの上限45万枚
            self.assertEqual(T._forge_kwargs("tsum_medal", {"tsum_medal": 450_000}), {"medal": 450_000})
            self.assertEqual(T._forge_kwargs("tsum_tsum_lv_pick", {"tsum_tsum_lv_pick": "1024"}), {"tsum_lv": 1024})
            self.assertEqual(T._forge_kwargs("tsum_all_lv", {}), {"all_tsum_lv": True})

    def test_pick_rejects_unowned_tsum(self):
        c = self._core()

        class FakeForge:
            def resources(self, info=None):
                return {"bcoin": 1_000_000}
            def get_info(self):
                return {"retcode": 0, "userinfo": {}, "tsuminfo": [{"tsumid": 5, "lv": 10}]}
            def max_tsum_level(self, tid, **kw):
                raise AssertionError("所持していないツムで実行してはいけない")

        res, msg = c.forge_sync(tsum_lv=1024, sess={"userid": "1"}, f=FakeForge())
        self.assertIsNone(res)
        self.assertIn("所持していません", msg)

    def test_all_tsum_lv_loops_owned_and_forces_autofill(self):
        c = self._core()
        calls = []

        class FakeForge:
            def get_info(self):
                return {"retcode": 0, "userinfo": {},
                        "tsuminfo": [{"tsumid": 5, "lv": 10}, {"tsumid": 1024, "lv": 20}]}
            def max_tsum_level(self, tid, **kw):
                calls.append((tid, kw.get("auto_fill_coins")))
                return {"status": "done", "lv": 50}

        res, msg = c.forge_sync(all_tsum_lv=True, sess={"userid": "1"}, f=FakeForge())
        self.assertEqual(res["status"], "done")
        self.assertEqual(res["done"], 2)
        self.assertTrue(all(af is True for _, af in calls))   # 全ツムもコイン自動補充
        self.assertEqual({tid for tid, _ in calls}, {5, 1024})

    def test_all_tsum_lv_stops_on_heart_out_and_reports_partial(self):
        c = self._core()

        class FakeForge:
            def get_info(self):
                return {"retcode": 0, "userinfo": {},
                        "tsuminfo": [{"tsumid": 5, "lv": 10}, {"tsumid": 1024, "lv": 20}]}
            def max_tsum_level(self, tid, **kw):
                if tid == 5:
                    return {"status": "done", "lv": 50}
                return {"status": "heart_ran_out", "lv": 25}

        res, msg = c.forge_sync(all_tsum_lv=True, sess={"userid": "1"}, f=FakeForge())
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["done"], 1)
        self.assertIn("ハート", msg)


class NicknameMenu(unittest.TestCase):
    """ニックネーム変更（文字入力メニュー）。通信はしない。"""
    @staticmethod
    def _core():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_core
        return tsum_core

    def test_validate_nickname(self):
        menus, qty, err = T.validate_order(["tsum_nickname"], {"tsum_nickname": "  たろう  "})
        self.assertEqual(err, "")
        self.assertEqual(qty["tsum_nickname"], "たろう")   # 前後の空白は落とす
        self.assertIn("文字を入力", T.validate_order(["tsum_nickname"], {"tsum_nickname": "   "})[2])
        self.assertIn("文字", T.validate_order(["tsum_nickname"], {"tsum_nickname": "あ" * 17})[2])
        self.assertIn("使えない", T.validate_order(["tsum_nickname"], {"tsum_nickname": "a\nb"})[2])

    def test_forge_kwargs(self):
        with patch.object(T, "_core", fake_core()):
            self.assertEqual(T._forge_kwargs("tsum_nickname", {"tsum_nickname": "ネオ"}), {"nickname": "ネオ"})

    def test_forge_sync_sets_nickname(self):
        c = self._core()
        rec = {}

        class FakeForge:
            def set_profile(self, hometsum=None, trophyid=0, nickname=None):
                rec["nick"] = nickname
                return {"retcode": 0}

        res, msg = c.forge_sync(nickname="ネオ", sess={"userid": "1"}, f=FakeForge())
        self.assertEqual(rec["nick"], "ネオ")
        self.assertIn("ネオ", msg)

    def test_forge_sync_nickname_failure_is_reported(self):
        c = self._core()

        class FakeForge:
            def set_profile(self, hometsum=None, trophyid=0, nickname=None):
                return {"retcode": 5, "retmsg": "だめ"}

        res, msg = c.forge_sync(nickname="x", sess={"userid": "1"}, f=FakeForge())
        self.assertIsNone(res)
        self.assertTrue(msg)


class GameSync(unittest.TestCase):
    """ゲーム内アクションのデータ同期ずれ(retcode 22)からの復旧。通信はしない。

    プレイ報酬でコインが変わった直後の上限解放などで、サーバーが
    「コイン残数が一致しません。データ反映のため一度タイトルに戻ります。」(retcode 22)
    を返す。これはセッション切れ(retcode 6)と同じく「取り直して再試行せよ」の意なので、
    post() が再ログイン＋1回やり直す。
    """
    @staticmethod
    def _forge_cls():
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsum_engine"))
        import tsum_forge
        return tsum_forge.Forge

    def test_retcode22_coin_desync_is_classified_as_resync(self):
        F = self._forge_cls()
        self.assertTrue(F._needs_session_resync(
            {"retcode": 22, "retsubcode": 2, "retmsg": "コイン残数が一致しません。データ反映のため一度タイトルに戻ります。"}))
        self.assertTrue(F._needs_session_resync({"retcode": 6}))
        self.assertFalse(F._needs_session_resync({"retcode": 0}))
        self.assertFalse(F._needs_session_resync({"retcode": 22, "retsubcode": 9, "retmsg": "同期と無関係なエラー"}))

    def test_post_resyncs_and_retries_on_retcode22(self):
        F = self._forge_cls()
        fg = F(userid="1", hashv="h" * 8, checkval="cv", proxy=None, user_token="t")
        calls = []
        responses = [
            {"retcode": 22, "retsubcode": 2, "retmsg": "コイン残数が一致しません。データ反映のため一度タイトルに戻ります。"},
            {"retcode": 0, "ok": True},
        ]
        def fake_post_once(path, pairs):
            calls.append(path)
            return responses[min(len(calls) - 1, len(responses) - 1)]
        fg._post_once = fake_post_once
        fg.refresh_session = lambda: True
        out = fg.post("releaseTsumLv.nhn", [("tsumid", 1009)])
        self.assertEqual(out.get("retcode"), 0)
        self.assertEqual(len(calls), 2)   # 1回目22 → 再ログイン → 2回目で成功

    def test_post_does_not_loop_if_resync_still_fails(self):
        F = self._forge_cls()
        fg = F(userid="1", hashv="h" * 8, checkval="cv", proxy=None, user_token="t")
        calls = []
        def fake_post_once(path, pairs):
            calls.append(path)
            return {"retcode": 22, "retsubcode": 2, "retmsg": "コイン残数が一致しません。"}
        fg._post_once = fake_post_once
        fg.refresh_session = lambda: True
        out = fg.post("releaseTsumLv.nhn", [("tsumid", 1009)])
        self.assertEqual(out.get("retcode"), 22)   # 2回目も22ならそのまま返す（無限ループしない）
        self.assertEqual(len(calls), 2)


class Order(unittest.TestCase):
    """注文（/run）と保存の形。ゲームへの通信はしない。"""

    def setUp(self):
        self.p = patch.object(A, "PAYMENTS_ENABLED", True)
        self.p.start()
        self.o = patch.dict(A._orders, {}, clear=True)
        self.o.start()
        self.j = patch.dict(A._jobs, {}, clear=True)
        self.j.start()
        self.h = patch.object(G, "history_upsert")
        self.h.start()
        self.s = patch.object(G, "save_orders")
        self.s.start()
        self.c = A.app.test_client()

    def tearDown(self):
        for p in (self.s, self.h, self.j, self.o, self.p):
            p.stop()

    def body(self, **over):
        out = {"tsum": {"mode": "line", "login": "a@example.com", "password": "pw",
                        "menus": ["tsum_coin"], "qty": {"tsum_coin": "100"}}}
        out["tsum"].update(over)
        return out

    def test_order_is_created_with_the_server_amount(self):
        r = self.c.post("/run", json=self.body())
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["amount"], pricing.PRICES["tsum_coin"])
        self.assertNotIn("job", j)
        order = A._orders[j["order"]]
        self.assertEqual(order["job"]["mode"], "tsum")
        self.assertEqual(order["arguments"][0]["menus"], ["tsum_coin"])
        self.assertNotIn("a@example.com", order["summary"])
        self.assertNotIn("pw", order["summary"].split("／")[0])

    def test_two_menus_cost_two_prices(self):
        j = self.c.post("/run", json=self.body(menus=["tsum_coin", "tsum_box"])).get_json()
        self.assertEqual(j["amount"], pricing.PRICES["tsum_coin"] + pricing.PRICES["tsum_box"])

    def test_bad_input_is_refused(self):
        r = self.c.post("/run", json=self.body(qty={}))
        self.assertEqual(r.status_code, 400)
        self.assertIn("数量", r.get_json()["error"])
        r = self.c.post("/run", json=self.body(menus=[]))
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/run", json=self.body(login="09012345678"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("電話番号", r.get_json()["error"])
        self.assertFalse(A._orders)

    def test_guest_create_order_needs_no_account(self):
        r = self.c.post("/run", json=self.body(menus=["tsum_guest_create"], qty={}, login="", password=""))
        self.assertEqual(r.status_code, 200)
        order = A._orders[r.get_json()["order"]]
        self.assertEqual(order["arguments"][0]["mode"], "new")
        self.assertEqual(order["transfer_key"], None)

    def test_same_account_cannot_run_twice_at_once(self):
        j = self.c.post("/run", json=self.body()).get_json()
        key = A._orders[j["order"]]["transfer_key"]
        with patch.object(A, "_active_transfers", {key}):
            r = self.c.post("/run", json=self.body())
        self.assertEqual(r.status_code, 409)

    def test_saved_order_round_trip(self):
        j = self.c.post("/run", json=self.body()).get_json()
        order = A._orders[j["order"]]
        back = A._order_from_json(A._order_to_json(order))
        self.assertEqual(back["arguments"][0], order["arguments"][0])
        self.assertEqual(back["transfer_key"], order["transfer_key"])

    def test_nyanko_order_round_trip_is_unchanged(self):
        j = self.c.post("/run", json={"items": ["XP"], "chars": "1", "cat_settings": {"1": {"form": 2}}}).get_json()
        order = A._orders[j["order"]]
        back = A._order_from_json(A._order_to_json(order))
        self.assertEqual(back["arguments"][7], {0: {"form": 2}})

    def test_lock_subject(self):
        payload = {"mode": "line", "login": "a@example.com"}
        self.assertEqual(A._lock_subject({"mode": "tsum"}, (payload,)), "tsum:a@example.com")
        self.assertEqual(A._lock_subject({"mode": "download"}, ("abc", "1234")), "abc")
        # 新しいアカウントを作る注文（ログインIDなし）は、共通の鍵を持たない＝作成の注文どうしが締め出し合わない
        self.assertEqual(A._lock_subject({"mode": "tsum"}, ({"mode": "new", "login": ""},)), "")
        self.assertEqual(A._lock_subject({"mode": "puni"}, ({"mode": "new", "login": ""},)), "")

    def test_tsum_orders_are_separated_from_nyanko_orders(self):
        self.c.post("/run", json=self.body())
        self.c.post("/run", json={"items": ["XP"]})
        rows = self.c.get("/api/orders/mine").get_json()["orders"]
        self.assertEqual(sorted(bool(o["tsum"]) for o in rows), [False, True])


class JobRun(unittest.TestCase):
    """ワーカープロセスの中の処理（tsum_service を差し替えて確かめる）。"""

    def job(self):
        with A.app.test_request_context("/tsum"):
            return A._new_tsum_job("line", ["tsum_coin"])

    def test_done_job_carries_lines_and_codes(self):
        out = {"ok": True, "error": "", "lines": ["■ コイン指定：完了"], "done": 1,
               "transfer": "ab12cd34", "confirm": "pw-9999", "moved": True}
        job = self.job()
        with patch.object(A.tsum_service, "run_order", return_value=out):
            A._run_tsum_job(job, {"mode": "guest", "login": "x", "password": "y",
                                  "menus": ["tsum_coin"], "qty": {"tsum_coin": 100}})
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"], {"transfer": "ab12cd34", "confirm": "pw-9999"})
        self.assertEqual(job["tsum"]["lines"], ["■ コイン指定：完了"])
        self.assertEqual(job["step"], A.TSUM_TOTAL_STEPS)

    def test_failed_job_reports_the_reason(self):
        out = {"ok": False, "error": "ハートが足りません", "lines": [], "done": 0,
               "transfer": None, "confirm": None, "moved": False}
        job = self.job()
        with patch.object(A.tsum_service, "run_order", return_value=out):
            A._run_tsum_job(job, {"mode": "line", "login": "x", "password": "y", "menus": ["tsum_coin"], "qty": {}})
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"], "ハートが足りません")
        self.assertFalse(job["outcome_unknown"])

    def test_unexpected_error_hides_the_details(self):
        job = self.job()
        with patch.object(A.tsum_service, "run_order", side_effect=RuntimeError("password=secret-pw")):
            A._run_tsum_job(job, {"mode": "line", "login": "a@example.com", "password": "secret-pw",
                                  "menus": ["tsum_coin"], "qty": {}})
        self.assertEqual(job["status"], "error")
        self.assertIn("RuntimeError", job["error"])
        self.assertNotIn("secret-pw", job["error"])
        self.assertNotIn("secret-pw", "\n".join(job["log"]))

    def test_moved_without_a_transfer_is_marked_unknown(self):
        out = {"ok": False, "error": "発行できませんでした", "lines": [], "done": 1,
               "transfer": None, "confirm": None, "moved": True}
        job = self.job()
        with patch.object(A.tsum_service, "run_order", return_value=out):
            A._run_tsum_job(job, {"mode": "guest", "login": "x", "password": "y", "menus": ["tsum_coin"], "qty": {}})
        self.assertTrue(job["outcome_unknown"])


class Captcha(unittest.TestCase):
    def setUp(self):
        self.j = patch.dict(A._jobs, {}, clear=True)
        self.j.start()
        self.pipes = patch.dict(A._job_pipes, {}, clear=True)
        self.pipes.start()
        self.c = A.app.test_client()

    def tearDown(self):
        self.pipes.stop()
        self.j.stop()

    def test_unknown_job(self):
        r = self.c.post("/api/jobs/nope/captcha", json={"text": "AB12"})
        self.assertEqual(r.status_code, 404)

    def test_empty_text(self):
        r = self.c.post("/api/jobs/nope/captcha", json={"text": "  "})
        self.assertEqual(r.status_code, 400)

    def test_not_waiting(self):
        with self.c:
            self.c.get("/tsum")                      # このブラウザの利用者番号を作る
            job = A._new_tsum_job("line", ["tsum_coin"])
            A._jobs["j1"] = job
            r = self.c.post("/api/jobs/j1/captcha", json={"text": "AB12"})
            self.assertEqual(r.status_code, 409)

    def test_answer_is_sent_to_the_worker(self):
        sent = []
        with self.c:
            self.c.get("/tsum")
            job = A._new_tsum_job("line", ["tsum_coin"])
            job["captcha"] = {"image": "data:image/png;base64,AA", "asked": 0, "wait": 10}
            A._jobs["j2"] = job
            A._job_pipes["j2"] = types.SimpleNamespace(send=sent.append)
            r = self.c.post("/api/jobs/j2/captcha", json={"text": "ab12"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sent, [{"captcha": "ab12", "id": None}])

    def test_answer_for_an_old_image_is_refused(self):
        """画像が新しくなったあとに、前の画像への答えが届いても渡さない。"""
        sent = []
        with self.c:
            self.c.get("/tsum")
            job = A._new_tsum_job("line", ["tsum_coin"])
            job["captcha"] = {"id": "new", "image": "data:image/png;base64,AA", "asked": 0, "wait": 10}
            A._jobs["j4"] = job
            A._job_pipes["j4"] = types.SimpleNamespace(send=sent.append)
            r = self.c.post("/api/jobs/j4/captcha", json={"text": "ab12", "id": "old"})
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.get_json()["code"], "captcha_changed")
            ok = self.c.post("/api/jobs/j4/captcha", json={"text": "cd34", "id": "new"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(sent, [{"captcha": "cd34", "id": "new"}])

    def test_status_shows_the_captcha_and_the_result(self):
        with self.c:
            self.c.get("/tsum")
            job = A._new_tsum_job("line", ["tsum_coin"])
            job["captcha"] = {"image": "data:image/png;base64,AA", "asked": 0, "wait": 10}
            job["tsum"] = {"lines": ["■ コイン指定：完了"], "moved": False, "done": 1, "menus": ["コイン指定"]}
            A._jobs["j3"] = job
            j = self.c.get("/status/j3").get_json()
        self.assertEqual(j["captcha"]["image"], "data:image/png;base64,AA")
        self.assertEqual(j["tsum"]["lines"], ["■ コイン指定：完了"])


class Page(unittest.TestCase):
    def test_page_opens_with_every_menu(self):
        client = A.app.test_client()
        tsum = client.get("/tsum")
        self.assertEqual(tsum.status_code, 200)
        body = tsum.get_data(as_text=True)
        for key in T.MENUS:
            self.assertIn(f'data-key="{key}"', body)

    def test_home_is_the_big_menu_and_each_game_is_its_own_page(self):
        """トップ（/）が大メニュー。にゃんこ（/nyanko）とツムツム（/tsum）は別のページなので、
        ブラウザの戻るボタンで素直に行き来できる（重ねて出す方式は戻るでおかしくなった）。"""
        client = A.app.test_client()
        home = client.get("/").get_data(as_text=True)
        self.assertIn('href="/nyanko"', home)
        self.assertIn('href="/tsum"', home)
        self.assertNotIn('id="v-start"', home)              # にゃんこの画面そのものは入っていない
        nyanko = client.get("/nyanko").get_data(as_text=True)
        self.assertIn('id="v-start"', nyanko)
        self.assertNotIn('id="gamePick"', nyanko)            # 重ねて出す大メニューはもう無い
        self.assertIn('href="/"', nyanko)
        tsum = client.get("/tsum").get_data(as_text=True)
        self.assertIn('href="/"', tsum)

    def test_tsum_page_can_resume_a_paid_order_by_number(self):
        """ツムツムの画面に「注文番号で再開」の入口がある（別端末・画面を閉じた・画像認証で止まった人向け）。
        バックエンドの /api/orders/<id>/claim は test_order_flow で担保。ここは画面側の導線が消えないよう固定する。"""
        tsum = A.app.test_client().get("/tsum").get_data(as_text=True)
        self.assertIn('id="claimNo"', tsum)
        self.assertIn('id="claimGo"', tsum)
        # 再開の処理そのものは、ツムツム・ぷにぷに共通の static/shop.js にある（画面はそれを読み込む）
        self.assertIn('src="/static/shop.js', tsum)
        shop_js = A.app.test_client().get("/static/shop.js").get_data(as_text=True)
        self.assertIn('"/api/orders/" + encodeURIComponent(no) + "/claim"', shop_js)
        # にゃんこ側にも元からある（両方の画面で再開できる）
        nyanko = A.app.test_client().get("/nyanko").get_data(as_text=True)
        self.assertIn('id="claimNo"', nyanko)

    def test_old_entry_redirects_to_nyanko(self):
        client = A.app.test_client()
        r = client.get("/?game=nyanko")
        self.assertEqual(r.status_code, 301)
        self.assertTrue(r.headers["Location"].endswith("/nyanko"))
        self.assertIn("location.replace('/nyanko')", client.get("/").get_data(as_text=True))   # /#nyanko


class Images(unittest.TestCase):
    """画像（大メニュー・ツムツム画面・X のリンクプレビュー・アイコン）がそろっていて、画面から参照されていること。"""

    FILES = ["game-nyanko.webp", "game-nyanko.jpg", "game-tsum.webp", "game-tsum.jpg",
             "ogp-home.jpg", "favicon.ico", "icon-192.png", "icon-512.png", "apple-touch-icon.png"]
    # 店名や連絡先が描き込まれた画像。お店ごとに用意するもので、無くても画面は成り立つ（site_config.py）
    SHOP_BRANDED = ["tsum-flow.webp", "tsum-flow.jpg", "flow.webp", "flow.jpg", "ogp-nyanko.jpg", "ogp-tsum.jpg"]

    def test_files_are_served(self):
        client = A.app.test_client()
        static = os.path.join(os.path.dirname(os.path.abspath(A.__file__)), "static")
        present = [n for n in self.SHOP_BRANDED if os.path.isfile(os.path.join(static, n))]
        for name in self.FILES + present:
            r = client.get("/static/" + name)
            self.assertEqual(r.status_code, 200, name)
            self.assertGreater(len(r.data), 1000, name)
            r.close()
        r = client.get("/favicon.ico")
        self.assertEqual(r.status_code, 200)
        r.close()

    def test_link_preview_uses_https_behind_caddy(self):
        client = A.app.test_client()
        headers = {"X-Forwarded-Proto": "https", "Host": "shop.example"}
        home = client.get("/", headers=headers).get_data(as_text=True)
        self.assertIn('content="https://shop.example/static/ogp-home.jpg?v=1"', home)
        self.assertIn("game-nyanko.webp", home)
        self.assertIn("game-tsum.webp", home)
        main = client.get("/nyanko", headers=headers).get_data(as_text=True)
        og = site_config.og_images()   # お店用の画像があればそれ、無ければゲームの絵
        self.assertIn(f'content="https://shop.example{og["nyanko"]["src"]}"', main)
        self.assertIn('content="https://shop.example/nyanko"', main)
        tsum = client.get("/tsum", headers=headers).get_data(as_text=True)
        self.assertIn(f'content="https://shop.example{og["tsum"]["src"]}"', tsum)
        self.assertIn('content="https://shop.example/tsum"', tsum)
        self.assertEqual("tsum-flow.webp" in tsum, site_config.flow_images()["tsum"])   # 図解は、画像があるときだけ出す
        for page in (home, main, tsum):
            self.assertIn('rel="apple-touch-icon"', page)
            self.assertIn('name="twitter:card" content="summary_large_image"', page)


if __name__ == "__main__":
    unittest.main()


class RateLimit(unittest.TestCase):
    def test_too_many_orders_in_a_row_are_refused(self):
        with patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True), \
             patch.object(G, "save_orders"), patch.object(G, "history_upsert"), \
             patch.dict(A._hits, {}, clear=True), patch.object(A, "MAX_UNPAID_PER_OWNER", 10 ** 6):
            client = A.app.test_client()
            body = {"tsum": {"mode": "new", "login": "", "password": "",
                             "menus": ["tsum_guest_create"], "qty": {}}}
            codes = [client.post("/run", json=body).status_code for _ in range(22)]
        self.assertEqual(codes[:20], [200] * 20)
        self.assertEqual(codes[20], 429)


class WorkerCaptcha(unittest.TestCase):
    """実行プロセス側：前の画像への遅れた答えを捨て、今の画像の答えだけを使う。"""

    def test_stale_answer_is_dropped(self):
        job = {"log": [], "captcha": None}

        class FakePipe:
            def __init__(self):
                self.queue = [{"captcha": "OLD1", "id": "previous"}]   # 前回のタイムアウト後に届いた答え
                self.answered = False

            def poll(self, timeout=0):
                if self.queue:
                    return True
                if not self.answered and job.get("captcha"):
                    self.queue.append({"captcha": "OLD2", "id": "wrong"})
                    self.queue.append({"captcha": "NEW", "id": job["captcha"]["id"]})
                    self.answered = True
                    return True
                return False

            def recv(self):
                return self.queue.pop(0)

        with patch.object(A, "_worker_pipe", FakePipe()), patch.object(A, "_publish_job"):
            text = A._tsum_captcha(job, b"PNG")
        self.assertEqual(text, "NEW")
        self.assertIsNone(job["captcha"])

    def test_no_answer_returns_empty(self):
        job = {"log": [], "captcha": None}
        pipe = types.SimpleNamespace(poll=lambda timeout=0: False, recv=lambda: None)
        with patch.object(A, "_worker_pipe", pipe), patch.object(A, "_publish_job"), \
             patch.object(A, "TSUM_CAPTCHA_WAIT", 0):
            self.assertEqual(A._tsum_captcha(job, b"PNG"), "")




class PremiumBoxPlus(unittest.TestCase):
    """プレミアムBOX+（メダルで引く）：メニュー、ガチャと値段の見つけ方、結果の文"""

    ROW = {"gachaid": 12011010, "type": 64, "name": "プレミアムBOX+追加(新ツム全部)", "listprice": 10000, "currprice": 10000}

    def _core(self):
        return NewMenus._core()

    def _forge(self, c, rows, result):
        seen = {"ids": [], "kw": None}

        class FakeForge:
            def get_mast(self_):
                return {"retcode": 0, "gachamst": rows}
            def draw_with_medals(self_, gid, **kw):
                seen["ids"].append(gid); seen["kw"] = kw
                return dict(result)
        c._GACHA_CACHE.update(ts=0.0, ids=None)
        return FakeForge(), seen

    def _run(self, c, f):
        with patch.dict(os.environ, {"TSUM_PREMIUM_PLUS_PAYTYPE": ""}):
            return c.forge_sync(gacha_plus=0, sess={"userid": "1"}, f=f, auto_fill_coins=False)

    def test_menu_price_kwargs_and_runs_after_medals(self):
        self.assertIn("tsum_premium_plus", T.MENUS)
        self.assertIn("tsum_premium_plus", pricing.PRICES)
        with patch.object(T, "_core", fake_core()):
            self.assertEqual(T._forge_kwargs("tsum_premium_plus", {"tsum_premium_plus": "30"}),
                             {"gacha_plus": 0, "gacha_plus_count": 30})
        self.assertEqual(T.value_limits("tsum_premium_plus"), (1, T.PREMIUM_PLUS_MAX_DRAWS))
        self.assertIn("範囲", T.validate_order(["tsum_premium_plus"], {"tsum_premium_plus": "0"})[2])
        self.assertEqual(T.validate_order(["tsum_premium_plus"], {"tsum_premium_plus": "25"})[2], "")
        self.assertEqual(T.sort_menus(["tsum_premium_plus", "tsum_medal_max", "tsum_coin", "tsum_medal"]),
                         ["tsum_coin", "tsum_medal", "tsum_medal_max", "tsum_premium_plus"])

    def test_name_match(self):
        c = self._core()
        for name in ("プレミアムBOX+", "プレミアムＢＯＸ＋", "プレミアムbox +", "プレミアムBOXプラス", self.ROW["name"]):
            self.assertTrue(c._is_box_plus_name(name), name)
        self.assertFalse(c._is_box_plus_name("プレミアムBOX"))

    def test_uses_paytype_1_and_price_from_master(self):
        c = self._core()
        rows = [{"gachaid": 11, "type": 11, "name": "プレミアムBOX"}, self.ROW]
        f, seen = self._forge(c, rows, {"status": "done", "draws": 75, "medal": 0, "price": 10000, "spent_medal": 750000})
        res, msg = self._run(c, f)
        self.assertEqual(seen["ids"], [12011010])
        self.assertEqual((seen["kw"]["paytype"], seen["kw"]["price"]), (1, 10000))
        self.assertIn("メダルがなくなるまで引きました（75連）", msg)
        self.assertIn("使ったメダル: 750,000枚", msg)
        self.assertIn("残りメダル: 0枚", msg)

    def test_type_fallback_and_not_running(self):
        c = self._core()
        f, seen = self._forge(c, [{"gachaid": 11, "type": 11}, {"gachaid": 64, "type": 64, "currprice": 500}],
                              {"status": "done", "draws": 10, "medal": 1, "price": 500, "spent_medal": 5000})
        self._run(c, f)
        self.assertEqual((seen["ids"], seen["kw"]["price"]), ([64], 500))
        f, seen = self._forge(c, [{"gachaid": 11, "type": 11}], {})
        res, msg = self._run(c, f)
        self.assertIsNone(res)
        self.assertIn("開催されていない", msg)

    def test_result_messages(self):
        c = self._core()
        cases = [
            # 実機のログ（所持 1,754 枚・1回 10,000 枚）
            ({"status": "no_medal", "draws": 0, "medal": 1754, "price": 10000}, False, "所持 1,754枚 ／ 1回 10,000枚"),
            ({"status": "present_pending", "draws": 0, "medal": 750000, "price": 10000}, False, "プレゼントBOX"),
            ({"status": "present_pending", "draws": 20, "medal": 550000, "price": 10000, "spent_medal": 200000}, True, "20連 引いたところで"),
            ({"status": "wrong_currency", "draws": 1, "medal": 5, "price": 10000}, False, "メダル以外が減った"),
            ({"status": "max_reached", "draws": 10000, "medal": 9, "price": 1, "spent_medal": 10000}, True, "上限まで引きました"),
            ({"status": "stopped", "draws": 0, "medal": 5, "price": 10000, "retcode": 8, "msg": "x"}, False, "retcode=8"),
            ({"status": "network_error", "draws": 30, "medal": 5, "price": 10000}, False, "30連 で止まりました"),
        ]
        for result, ok, text in cases:
            f, _ = self._forge(c, [self.ROW], result)
            res, msg = self._run(c, f)
            self.assertEqual(res is not None, ok, result)
            self.assertIn(text, msg)





class ServerDebugStaysOffCustomerStatus(unittest.TestCase):
    """内部ログ（[premium_plus] など）はサーバーの控えに出し、お客さんの状況欄には出さない"""

    def test_server_debug_writes_file_not_customer(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(T, "engine_dir", lambda: tmp), patch.object(T, "_DEBUG_PATH", None):
                T._server_debug("[premium_plus] gachaid=12011010 naisho")
            body = open(os.path.join(tmp, "tsum_debug.log"), encoding="utf-8").read()
            self.assertIn("[premium_plus] gachaid=12011010 naisho", body)

    def test_debug_hook_is_not_the_customer_log(self):
        # run_order は内部ログを _server_debug に向ける（お客さん向けの log には向けない）
        import inspect
        src = inspect.getsource(T.run_order)
        self.assertIn("DEBUG_HOOK = _server_debug", src)
        self.assertNotIn("DEBUG_HOOK = log", src)


class MedalCreditNeedsNoHeartPrecheck(unittest.TestCase):
    """メダル付与は、ハート0でも先回りで断らず、実際にゲーム開始を試す（お客さんの環境で通ったため）"""

    def _core(self):
        return NewMenus._core()

    def _fake(self, start_ok=True, bmedal_after=50000):
        rec = {"game_start": 0, "game_end": 0}

        class FakeForge:
            def get_info(self_):
                return {"retcode": 0, "userinfo": {"bheart": 0, "pheart": 0, "bmedal": 0, "bcoin": 100},
                        "tsuminfo": [{"tsumid": 1, "lv": 10, "tsumcnt": 5, "setflg": 1}]}
            def set_profile(self_, **kw):
                return {"retcode": 0}
            def unblock_event_state(self_, *a, **k):
                return False
            def detect_active_event(self_, *a, **k):
                return "0"
            def event_candidates(self_, *a, **k):
                return ["0"]
            def game_retire(self_):
                return {"retcode": 0}
            def game_start(self_, tsumid=1, hearttype=0, probmstver="2", eventid=None):
                rec["game_start"] += 1
                if not start_ok:
                    return {"retcode": 8, "retmsg": "だめ"}
                return {"retcode": 0, "userinfo": {"playcode": "pc", "bmedal": 0, "bcoin": 100}}
            def game_end(self_, pc, **kw):
                rec["game_end"] += 1
                return {"retcode": 0, "userinfo": {"bmedal": bmedal_after, "bcoin": 100}}
        return FakeForge(), rec

    def test_zero_hearts_still_tries_and_credits_medal(self):
        c = self._core()
        f, rec = self._fake(start_ok=True)
        res, msg = c.forge_sync(medal=50000, sess={"userid": "1"}, f=f, auto_fill_coins=False)
        self.assertGreaterEqual(rec["game_start"], 1)       # 先回りで断らず、ゲーム開始を試した
        self.assertGreaterEqual(rec["game_end"], 1)
        self.assertIsNotNone(res)
        self.assertIn("メダル", msg)

    def test_medal_chunk_start_credits_whole_round_in_one_game(self):
        # ハート1つ（game_start は1回だけ成功）で、450,000 を1プレイでまとめて付与する
        c = self._core()
        rec = {"starts": 0, "ends": [], "held": 0}

        class FakeForge:
            def get_info(self_):
                return {"retcode": 0, "userinfo": {"bheart": 1, "pheart": 0, "bmedal": rec["held"], "bcoin": 100},
                        "tsuminfo": [{"tsumid": 1, "lv": 10, "tsumcnt": 5, "setflg": 1}]}
            def set_profile(self_, **kw): return {"retcode": 0}
            def unblock_event_state(self_, *a, **k): return False
            def detect_active_event(self_, *a, **k): return "0"
            def event_candidates(self_, *a, **k): return ["0"]
            def game_retire(self_): return {"retcode": 0}
            def game_start(self_, tsumid=1, hearttype=0, probmstver="2", eventid=None):
                rec["starts"] += 1
                if rec["starts"] > 1:
                    return {"retcode": 8}           # ハートは1つだけ
                return {"retcode": 0, "userinfo": {"playcode": "pc", "bmedal": rec["held"], "bcoin": 100}}
            def game_end(self_, pc, **kw):
                rec["ends"].append(int(kw["medal"])); rec["held"] += int(kw["medal"])
                return {"retcode": 0, "userinfo": {"bmedal": rec["held"], "bcoin": 100}}

        res, msg = c.forge_sync(medal=450000, medal_chunk_start=450000, sess={"userid": "1"},
                                f=FakeForge(), auto_fill_coins=False)
        self.assertEqual(rec["starts"], 1)          # ハート1つ＝1プレイ
        self.assertEqual(rec["ends"], [450000])     # その1プレイで全額
        self.assertEqual(rec["held"], 450000)

    def test_zero_hearts_and_start_rejected_reports_heart(self):
        c = self._core()
        f, rec = self._fake(start_ok=False)
        res, msg = c.forge_sync(medal=50000, sess={"userid": "1"}, f=f, auto_fill_coins=False)
        self.assertGreaterEqual(rec["game_start"], 1)       # 実際に試してから
        self.assertIsNone(res)
        self.assertIn("ハート", msg)                         # 本当に開始できなければハート不足として返す


class PremiumBoxPlusCount(unittest.TestCase):
    """回数を指定して引く：足りないメダルをその都度出してから引く"""

    PRICE = 10000

    def _setup(self, medal, fill_limit=None, presents_after=None):
        c = NewMenus._core()
        st = {"medal": medal, "fills": [], "rounds": [], "drawn": 0}
        price = self.PRICE

        class FakeForge:
            _wallet = staticmethod(lambda info: {"bmedal": st["medal"], "bcoin": 0, "bruby": 0, "pruby": 0})
            def get_mast(self_):
                return {"retcode": 0, "gachamst": [dict(PremiumBoxPlus.ROW)]}
            def get_info(self_):
                return {}
            def draw_with_medals(self_, gid, price=None, paytype=None, max_draws=0, **kw):
                st["rounds"].append(max_draws)
                n = min(max_draws, st["medal"] // price)
                status = "max_reached"
                if presents_after is not None and st["drawn"] + n > presents_after:
                    n = max(0, presents_after - st["drawn"]); status = "present_pending"
                st["medal"] -= n * price; st["drawn"] += n
                return {"status": status if n == max_draws or status == "present_pending" else "done",
                        "draws": n, "medal": st["medal"], "price": price, "spent_medal": n * price}
        real = c.forge_sync

        def fake_sync(**kw):
            if kw.get("gacha_plus") is not None:
                return real(**kw)
            add = kw["medal"] if fill_limit is None else min(kw["medal"], max(0, fill_limit - sum(st["fills"])))
            st["fills"].append(add); st["medal"] += add
            return ({"retcode": 0}, "ok") if add else (None, "送信に失敗しました。")
        c._GACHA_CACHE.update(ts=0.0, ids=None)
        self.addCleanup(setattr, c, "forge_sync", real)
        c.forge_sync = fake_sync
        return c, FakeForge(), st

    def _run(self, c, f, count):
        with patch.dict(os.environ, {"TSUM_PREMIUM_PLUS_PAYTYPE": ""}):
            return c.forge_sync(gacha_plus=0, gacha_plus_count=count, sess={"userid": "1"}, f=f, auto_fill_coins=False)

    def test_real_account_1754_medals_30_draws(self):
        c, f, st = self._setup(medal=1754)
        res, msg = self._run(c, f, 30)
        self.assertEqual(st["fills"], [300000 - 1754])         # 30連ぶんに足りない分だけ出す
        self.assertEqual((res["status"], res["draws"], st["medal"]), ("count_done", 30, 0))
        self.assertIn("30連 引きました", msg)
        self.assertIn("使ったメダル: 300,000枚", msg)

    def test_100_draws_fill_450k_each_round(self):
        c, f, st = self._setup(medal=0)
        res, msg = self._run(c, f, 100)
        self.assertEqual(st["rounds"], [45, 45, 10])
        self.assertEqual(st["fills"], [450000, 450000, 100000])   # 使い切るたびに45万枚（最後は残りの分だけ）
        self.assertEqual((res["draws"], st["medal"]), (100, 0))

    def test_fill_failure_is_retried_before_giving_up(self):
        c, f, st = self._setup(medal=0)
        f.refresh_session = lambda: True
        real_fake = c.forge_sync
        fails = {"n": 2}
        def flaky(**kw):
            if kw.get("gacha_plus") is None and fails["n"] > 0:
                fails["n"] -= 1
                return None, "送信に失敗しました。"
            return real_fake(**kw)
        c.forge_sync = flaky
        with patch.object(c.time, "sleep", lambda s: None):
            res, msg = self._run(c, f, 90)
        self.assertEqual(res["draws"], 90)

    def test_enough_medals_adds_nothing_and_keeps_the_rest(self):
        c, f, st = self._setup(medal=750000)
        res, msg = self._run(c, f, 5)
        self.assertEqual(st["fills"], [])
        self.assertEqual((res["draws"], st["medal"]), (5, 700000))

    def test_fill_runs_short_draws_what_it_can_and_says_so(self):
        c, f, st = self._setup(medal=0, fill_limit=250000)
        res, msg = self._run(c, f, 60)
        self.assertEqual(res["draws"], 25)
        self.assertIn("25連 引きました（ご指定 60連のうち", msg)

    def test_fill_fails_completely(self):
        c, f, st = self._setup(medal=1754, fill_limit=0)
        res, msg = self._run(c, f, 10)
        self.assertIsNone(res)
        self.assertIn("メダルを用意できませんでした", msg)
        self.assertEqual(st["rounds"], [])

    def test_presents_stop_midway(self):
        c, f, st = self._setup(medal=0, presents_after=50)
        res, msg = self._run(c, f, 100)
        self.assertEqual(res["draws"], 50)
        self.assertIn("50連 引いたところで止まりました", msg)


class DrawWithMedals(unittest.TestCase):
    """Forge.draw_with_medals を、実機のログと同じ返事をする偽のサーバー相手に動かす"""

    PRICE = 10000

    def _forge(self, medal, multi=True, presents=False, coin_cost=0, ruby_cost=0, present_after=None, multi_price=None):
        Forge = NewMenus._core().Forge
        st = {"medal": medal, "coin": 43763516, "ruby": 0, "calls": [], "relogin": 0, "drawn": 0}
        price = self.PRICE

        class Fake:
            _WALLET_KEYS = Forge._WALLET_KEYS
            _wallet = Forge.__dict__["_wallet"].__get__(None, Forge)
            _retmsg = staticmethod(Forge.__dict__["_retmsg"].__func__)
            draw_with_medals = Forge.draw_with_medals
            def _ui(self_):
                return {"userinfo": {"bmedal": st["medal"], "pmedal": 0, "bcoin": st["coin"], "bruby": st["ruby"], "pruby": 0}}
            def get_info(self_):
                return self_._ui()
            def refresh_session(self_):
                st["relogin"] += 1
                return True
            def _draw(self_, n, paytype, cost):
                st["calls"].append((n, paytype))
                if presents or (present_after is not None and st["drawn"] >= present_after):
                    return {"retcode": 37, "retmsg": "ツムのプレゼントがあります。\n一度ホームに戻ります。", "link": "-1"}
                if paytype != 1:
                    return {"retcode": 8, "retmsg": "入力パラメータで\nエラーが発生しました。\n一度タイトルに戻ります。"}
                if st["medal"] < cost:
                    return {"retcode": 602, "retmsg": "メダルの使用に\n失敗しました。\n一度タイトルに戻ります。"}
                st["medal"] -= cost; st["drawn"] += n
                st["coin"] -= coin_cost * n; st["ruby"] -= ruby_cost * n
                return dict(retcode=0, **self_._ui())
            def gacha_multi(self_, gid, paytype):
                if not multi:
                    st["calls"].append((10, paytype))
                    return {"retcode": 8, "retmsg": "入力パラメータで\nエラーが発生しました。\n一度タイトルに戻ります。"}
                return self_._draw(10, paytype, multi_price or price * 10)
            def gacha_single(self_, gid, paytype):
                return self_._draw(1, paytype, price)
        return Fake(), st

    def _go(self, f, **kw):
        kw.setdefault("price", self.PRICE)
        return f.draw_with_medals(12011010, log=None, **kw)

    def test_real_log_not_enough_medals_sends_nothing(self):
        f, st = self._forge(medal=1754)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"], r["medal"], r["price"]), ("no_medal", 0, 1754, 10000))
        self.assertEqual(st["calls"], [])          # 602 を出さない＝タイトルに戻されない

    def test_750k_medals_draws_75_and_never_hits_602(self):
        f, st = self._forge(medal=750000)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"], r["medal"], r["spent_medal"]), ("done", 75, 0, 750000))
        self.assertEqual([n for n, _ in st["calls"]], [10] * 7 + [1] * 5)
        self.assertTrue(all(pt == 1 for _, pt in st["calls"]))
        self.assertEqual(st["relogin"], 0)

    def test_leftover_below_price_is_kept(self):
        f, st = self._forge(medal=34999)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"], r["medal"]), ("done", 3, 4999))

    def test_multi_not_supported_falls_back_to_singles(self):
        f, st = self._forge(medal=120000, multi=False)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"], r["medal"]), ("done", 12, 0))
        self.assertEqual(st["calls"][0], (10, 1))
        self.assertEqual(sum(1 for n, _ in st["calls"] if n == 10), 1)   # 10連は1回試すだけ
        self.assertEqual(st["relogin"], 1)                                 # 断られたあと入り直している

    def test_presents_pending_before_and_during(self):
        f, st = self._forge(medal=750000, presents=True)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"]), ("present_pending", 0))
        self.assertEqual(len(st["calls"]), 1)
        f, st = self._forge(medal=750000, present_after=20)
        r = self._go(f)
        self.assertEqual((r["status"], r["draws"], r["medal"]), ("present_pending", 20, 550000))

    def test_stops_if_coins_or_rubies_go_down(self):
        for kw in ({"coin_cost": 30000}, {"ruby_cost": 1}):
            f, st = self._forge(medal=750000, **kw)
            st["ruby"] = 100
            r = self._go(f)
            self.assertEqual(r["status"], "wrong_currency", kw)
            self.assertEqual(len(st["calls"]), 1)

    def test_unknown_price_uses_singles_and_learns_it(self):
        f, st = self._forge(medal=35000)
        r = self._go(f, price=None)
        self.assertEqual((r["status"], r["draws"], r["medal"], r["price"]), ("done", 3, 5000, 10000))
        self.assertTrue(all(n == 1 for n, _ in st["calls"]))

    def test_max_draws(self):
        f, st = self._forge(medal=10**9)
        r = self._go(f, max_draws=25)
        self.assertEqual((r["status"], r["draws"]), ("max_reached", 25))

    def test_wrong_paytype_is_reported_not_looped(self):
        f, st = self._forge(medal=750000)
        r = self._go(f, paytype=2)
        self.assertEqual((r["status"], r["draws"], r["retcode"]), ("stopped", 0, 8))
        self.assertLessEqual(len(st["calls"]), 3)


class TsumOrphans(unittest.TestCase):
    """引き継ぎを出せなかったアカウントの控え：一覧と再発行"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "tsum_guest_orphans.json")
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump([{"ts": "2026-11-28 13:55:11", "orig_migration_id": "abcd1234", "uuid": "u",
                        "userToken": "tok", "userid": "1234569625", "hash": "h", "checkval": "old"}], fh)
        self.p = patch.object(T, "engine_dir", lambda: self.tmp.name)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def _core(self, issue_ok=True, relogin_ok=True):
        saved = {}

        class F:
            def __init__(self_, **kw):
                self_.checkval, self_.hash, self_.userid = "", "", kw.get("userid")
            def get_public_key(self_):
                pass
            def refresh_session(self_):
                self_.checkval, self_.hash = "new", "h2"
                return relogin_ok

        def issue(sess, proxies):
            saved["checkval"] = sess["checkval"]
            return ("newid123", "pw999") if issue_ok else (None, "だめ")
        c = types.SimpleNamespace(Forge=F, _game_api_proxy=lambda p: None, _proxies_dict=lambda p: None,
                                  tsum_guest=types.SimpleNamespace(guest_issue_transfer=issue),
                                  _save_guest_transfer=lambda *a: saved.setdefault("transfer", a))
        return c, saved

    def test_list_masks_and_reissue_marks_resolved(self):
        rows = T.orphans()
        self.assertEqual(len(rows), 1)
        self.assertNotIn("1234569625", rows[0]["userid"])
        c, saved = self._core()
        with patch.object(T, "core", lambda: c):
            new_id, pw, err = T.reissue_orphan(rows[0]["idx"])
        self.assertEqual((new_id, pw, err), ("newid123", "pw999", ""))
        self.assertEqual(saved["checkval"], "new")      # 入り直した値で発行している
        self.assertEqual(T.orphans(), [])
        with patch.object(T, "core", lambda: c):
            self.assertIn("発行済み", T.reissue_orphan(0)[2])

    def test_reissue_reports_relogin_failure(self):
        c, _ = self._core(relogin_ok=False)
        with patch.object(T, "core", lambda: c):
            new_id, pw, err = T.reissue_orphan(0)
        self.assertIsNone(new_id)
        self.assertIn("入り直せません", err)
        self.assertEqual(len(T.orphans()), 1)



class PickupGacha(unittest.TestCase):
    """ピックアップガチャ（コインで引く・上限15回）"""

    NOW = 1795000000
    ROWS = [{"gachaid": 11, "type": 11, "name": "プレミアムBOX", "currprice": 30000},
            {"gachaid": 501, "type": 70, "name": "ピックアップガチャ(ミッキー)", "currprice": 30000, "maxcnt": 15,
             "startdt": str(NOW - 100), "enddt": str(NOW + 100)},
            {"gachaid": 502, "type": 70, "name": "ピックアップガチャ(終了ずみ)", "currprice": 30000, "maxcnt": 15,
             "startdt": str(NOW - 900), "enddt": str(NOW - 500)}]

    def _core(self):
        return NewMenus._core()

    def _server(self, coin, already=0, limit=15, price=30000, presents=False, medal_cost=0):
        Forge = NewMenus._core().Forge
        st = {"coin": coin, "medal": 100, "used": already, "calls": 0, "fills": []}
        rows = self.ROWS

        class Fake:
            _WALLET_KEYS = Forge._WALLET_KEYS
            _wallet = Forge.__dict__["_wallet"].__get__(None, Forge)
            _retmsg = staticmethod(Forge.__dict__["_retmsg"].__func__)
            draw_pickup = Forge.draw_pickup
            def get_mast(self_):
                return {"retcode": 0, "gachamst": rows}
            def _ui(self_):
                return {"userinfo": {"bmedal": st["medal"], "bcoin": st["coin"], "bruby": 0, "pruby": 0}}
            def get_info(self_):
                return self_._ui()
            def resources(self_, info=None):
                return {"bcoin": st["coin"]}
            def fill_coins(self_, cap=0):
                st["fills"].append(cap); st["coin"] = max(st["coin"], cap)
            def refresh_session(self_):
                return True
            def gacha_single(self_, gid, paytype):
                st["calls"] += 1
                if presents:
                    return {"retcode": 37, "retmsg": "ツムのプレゼントがあります。"}
                if st["used"] >= limit:
                    return {"retcode": 30, "retmsg": "これ以上引けません"}
                if st["coin"] < price:
                    return {"retcode": 22, "retmsg": "コインが不足しています"}
                st["coin"] -= price; st["used"] += 1; st["medal"] -= medal_cost
                return dict(retcode=0, **self_._ui())
        return Fake(), st

    def _run(self, f, auto_fill=False):
        c = self._core()
        c._GACHA_CACHE.update(ts=0.0, ids=None)
        with patch.object(c.time, "time", lambda: self.NOW):
            return c.forge_sync(gacha_pickup=True, sess={"userid": "1"}, f=f, auto_fill_coins=auto_fill)

    def test_menu_price_kwargs(self):
        self.assertIn("tsum_pickup", T.MENUS)
        self.assertIn("tsum_pickup", pricing.PRICES)
        with patch.object(T, "_core", fake_core()):
            self.assertEqual(T._forge_kwargs("tsum_pickup", {}), {"gacha_pickup": True})

    def test_draws_exactly_15_and_skips_closed_gacha(self):
        f, st = self._server(coin=1_000_000)
        res, msg = self._run(f)
        self.assertEqual((res["draws"], st["calls"], st["coin"]), (15, 15, 1_000_000 - 450_000))
        self.assertIn("上限の15回まで引きました", msg)
        self.assertNotIn("終了ずみ", msg)

    def test_already_drawn_some_stops_at_server_limit(self):
        f, st = self._server(coin=1_000_000, already=10)
        res, msg = self._run(f)
        self.assertEqual(res["draws"], 5)
        self.assertIn("5回引いたところで上限になりました", msg)

    def test_not_enough_coins_sends_only_affordable_draws(self):
        f, st = self._server(coin=100_000)
        res, msg = self._run(f)
        self.assertEqual((res["draws"], st["calls"]), (3, 3))     # 4回目は送らない
        self.assertIn("コインが足りず 3回で止まりました", msg)

    def test_no_coins_at_all_is_failure(self):
        f, st = self._server(coin=10)
        res, msg = self._run(f)
        self.assertIsNone(res)
        self.assertEqual(st["calls"], 0)

    def test_auto_fill_tops_up_coins(self):
        f, st = self._server(coin=10)
        res, msg = self._run(f, auto_fill=True)
        self.assertEqual(res["draws"], 15)
        self.assertEqual(st["fills"], [10 + 450_000])

    def test_stops_if_medals_go_down(self):
        f, st = self._server(coin=1_000_000, medal_cost=1)
        res, msg = self._run(f)
        self.assertIsNone(res)
        self.assertEqual(st["calls"], 1)
        self.assertIn("コイン以外が減った", msg)

    def test_not_running_lists_open_gachas(self):
        f, st = self._server(coin=1_000_000)
        f.get_mast = lambda: {"retcode": 0, "gachamst": [self.ROWS[0]]}
        res, msg = self._run(f)
        self.assertIsNone(res)
        self.assertIn("開催されていない", msg)
        self.assertIn("プレミアムBOX(type11)", msg)
