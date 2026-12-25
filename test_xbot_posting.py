"""X の投稿（予約 → 実行 → 確認）の試験。X にはつながない：にせの X とにせのブラウザを使い、時計も進める。

いちばん大事な約束：どの段で落ちても・台帳に書けなくても・取り消しや変更が割りこんでも、1 つの回で投稿ボタンを押すのは多くて 1 回。"""
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("XBOT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "xbot"))

from xbot import ai, browser, control, health, logic, posting, store, worker  # noqa: E402

T0 = logic.parse_jst("2026-11-20T12:00")
HOURS2 = json.dumps({"type": "hours", "hours": 2, "anchor": T0})
real_db, real_claim, real_connect = store.db, posting._claim, sqlite3.connect


def fast_connect(*a, **k):
    """試験だけ：ディスクへの書き終わりを待たない。"""
    c = real_connect(*a, **k)
    c.execute("PRAGMA synchronous=OFF")
    return c


class Died(BaseException):
    """プロセスがここで落ちた（後始末もされない）。"""


class World:
    """にせの X と、故障の入れどころ。"""

    def __init__(self):
        self.now, self.tweets, self.texts, self.opened, self.log, self.claims = T0, [], [], [], [], []
        self.lands = True          # 押したら本当に出る
        self.gives_id = True       # 番号が取れる
        self.shows = True          # 自分の一覧に出る（False＝無いと言う・"unread"＝読めない）
        self.fail_open = self.fail_form = self.fail_after = None
        self.points, self.at, self.act = 0, None, None

    def point(self, name, busy=False):
        """故障を入れられる所。at 番めに来たら act を呼ぶ。busy＝台帳に書いている途中（ほかの書きこみは割りこめない）。"""
        self.points += 1
        if self.act and self.at is not None and self.points >= self.at:
            self.act(name, busy)


class FakeBrowser:
    def __init__(self, world):
        self.w = world

    def __call__(self):
        return self

    def __enter__(self):
        self.w.opened.append(self.w.now)
        self.w.point("open")
        if self.w.fail_open:
            raise self.w.fail_open
        return self

    def __exit__(self, *exc):
        if exc[0] is None or not issubclass(exc[0], Died):
            self.w.point("close")
        return False

    def post(self, text, images, dry, before_send=None):
        w = self.w
        w.point("form")
        if w.fail_form:
            raise w.fail_form
        w.texts.append((text, dry))
        if dry:
            return {"shot": "dry.png", "tweet_id": None}
        if not before_send():
            raise browser.Canceled("押す前にやめました")
        try:
            w.point("pressing")
            if w.lands:
                w.tweets.append((str((int(w.now * 1000) - 1288834974657 << 22) + len(w.tweets)), text, w.now))
            w.point("pressed")
            if w.fail_after:
                raise w.fail_after
        except Exception as e:
            raise browser.Unsure("出たか分かりません") from e
        return {"shot": "s.png", "tweet_id": w.tweets[-1][0] if w.lands and w.gives_id else None}

    def my_handle(self):
        return "me"

    def find_my_post(self, me, text, since, until):
        self.w.point("look")
        if self.w.shows == "unread":
            return "unread", "読めません"
        hit = [t for t in self.w.tweets if t[1] == text and since <= t[2] <= until]
        return ("found", hit[-1][0]) if hit and self.w.shows else ("absent", None)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = World()
        self.ai_calls = []
        self.p = [patch.object(time, "time", lambda: self.w.now), patch.object(posting, "Browser", FakeBrowser(self.w)),
                  patch.object(posting, "_claim", self.claim), patch.object(store, "db", self.db), patch.object(ai, "enabled", lambda: True),
                  patch.object(sqlite3, "connect", fast_connect), patch.object(ai, "rewrite_promo", self.rewrite), patch("builtins.print")]
        for x in self.p:
            x.start()
        control.stop.clear()
        self.fresh()

    def tearDown(self):
        control.stop.clear()
        self.shut()
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def shut(self):
        if getattr(self, "keep", None):
            self.keep.close()

    def fresh(self):
        """新しい台帳と、新しい X。"""
        self.shut()
        d = tempfile.mkdtemp(dir=self.tmp.name)
        for k, v in {"DATA_DIR": d, "DB_PATH": f"{d}/xbot.sqlite3", "UPLOAD_DIR": f"{d}/uploads", "SHOT_DIR": f"{d}/shots", "PROFILE_DIR": f"{d}/profile"}.items():
            setattr(store, k, v)
        os.makedirs(store.UPLOAD_DIR)
        self.w.__init__()
        self.ai_calls.clear()
        for k, v in {"dry_run": False, "max_posts_day": 50, "ai_rewrite": True}.items():
            store.put(k, v)
        self.keep = real_connect(store.DB_PATH)      # 開いたままにして、毎回の片づけ（WAL）を省く
        self.keep.execute("SELECT * FROM settings").fetchall()
        self.w.points = 0

    @contextmanager
    def db(self, write_first=False):
        """本物の台帳に、書く直前・書いた直後の「故障の入れどころ」を足したもの。"""
        with real_db(write_first) as d:
            n = d.total_changes
            yield d
            wrote = d.total_changes > n
            if wrote:
                self.w.point("書く前", busy=True)
        if wrote:
            self.w.point("書いた後")

    def claim(self, run_id):
        why = real_claim(run_id)
        if why == "":
            with real_db() as d:
                r = d.execute("SELECT post_id, slot FROM runs WHERE id=?", (run_id,)).fetchone()
            self.w.claims.append((r["post_id"], r["slot"]))
        return why

    def rewrite(self, text, insights="", recent=(), client=None):
        self.ai_calls.append(text)
        self.w.point("ai")
        return f"{text}（言い換え{len(self.ai_calls)}）", 0.01

    # ---- 道具
    def add(self, text="宣伝", at=0, repeat=None, images=(), source=None, state="scheduled"):
        with real_db() as d:
            return d.execute("INSERT INTO posts(text, images, at, created, repeat, source, state) VALUES(?,?,?,?,?,?,?)",
                             (text, json.dumps(list(images)), T0 + at, T0, repeat, source, state)).lastrowid

    def q(self, sql, *a):
        with real_db() as d:
            return [dict(r) for r in d.execute(sql, a)]

    def post(self, i):
        return self.q("SELECT * FROM posts WHERE id=?", i)[0]

    def runs(self, i=None):
        return self.q("SELECT * FROM runs WHERE ? IS NULL OR post_id=? ORDER BY id", i, i)

    def kids(self, i):
        return self.q("SELECT * FROM posts WHERE parent=? ORDER BY id", i)

    def events(self, level):
        return [e["msg"] for e in self.q("SELECT msg FROM events WHERE level=? ORDER BY id", level)]

    def drive(self, sec, step=20, check=True):
        """常駐の代わりに回す。落ちたら起動し直す。戻り値は、何かした回数。"""
        end, did = self.w.now + sec, 0
        while self.w.now < end:
            try:
                want = posting.post_waiting() if check else False
                got = posting.tick()
                did += got
                self.assertTrue(got or not want, "「出せる予約がある」と言ったのに、何もしなかった（ほかの仕事が進まなくなる）")
            except Died:
                self.w.act = None
                posting.recover()
            except sqlite3.Error:             # worker.step と同じ：つまずいても続ける（入れた故障のときだけ）
                if not self.w.act:
                    raise
            self.w.now += step
        return did

    def one_press_per_slot(self, msg=""):
        self.assertEqual(len(self.w.claims), len(set(self.w.claims)), f"同じ回で 2 回押した {msg}")
        self.assertLessEqual(len(self.w.tweets), len(set(self.w.claims)), msg)


# ---------------------------------------------------------------- ふつうの流れ
class Flow(Base):
    def test_one_off(self):
        i = self.add()
        self.assertTrue(posting.post_waiting())
        self.assertTrue(posting.tick())
        p, r = self.post(i), self.runs(i)[0]
        self.assertEqual((p["state"], p["done_at"], p["shot"], p["error"]), ("posted", T0, "s.png", None))
        self.assertEqual((r["state"], r["text"], r["submit_at"], r["tweet_id"]), ("posted", "宣伝", T0, self.w.tweets[0][0]))
        self.assertEqual(self.ai_calls, [])                    # 1 回だけの予約は言い換えない
        self.assertFalse(posting.post_waiting())
        self.assertEqual(self.drive(3600), 0)
        self.assertEqual(len(self.w.tweets), 1)

    def test_repeat_parent_is_always_scheduled(self):
        i = self.add(repeat=HOURS2)
        seen = []
        self.w.at, self.w.act = 1, lambda name, busy: None if busy else seen.append(self.post(i)["state"])
        self.assertTrue(posting.tick())
        self.assertEqual(set(seen), {"scheduled"})             # 投稿の途中も、予約は次の回を待っている
        self.assertEqual(self.post(i)["at"], T0 + 7200)
        k = self.kids(i)
        self.assertEqual([(x["state"], x["at"], x["text"]) for x in k], [("posted", T0, "宣伝（言い換え1）")])
        self.assertEqual(self.runs(i)[0]["child"], k[0]["id"])
        self.drive(7300)
        self.assertEqual([t[1] for t in self.w.tweets], ["宣伝（言い換え1）", "宣伝（言い換え2）"])

    def test_dry_never_presses(self):
        store.put("dry_run", True)
        a, b = self.add(), self.add(repeat=HOURS2)
        self.drive(100)
        self.assertEqual((self.post(a)["state"], self.kids(b)[0]["state"], self.w.claims), ("dry", "dry", []))
        self.assertEqual(posting.posted_times(), [])

    def test_same_time_goes_one_by_one(self):
        ids = [self.add(f"文{n}", repeat=HOURS2 if n % 2 else None) for n in range(5)]
        for n in range(5):
            self.assertTrue(posting.tick())
            self.assertEqual(len(self.w.tweets), n + 1)       # 1 回に 1 件
            self.w.now += 20
        self.assertFalse(posting.tick())
        self.assertEqual({r["post_id"] for r in self.runs()}, set(ids))
        self.one_press_per_slot()

    def test_final_text_has_the_live_invite(self):
        old, new = "https://discord." + "gg/OLDold11", "https://discord." + "gg/NEWnew22"
        store.put("invite_override", {"url": new, "until": T0 + 9e6})
        self.add("注文は " + old)
        posting.tick()
        self.assertEqual(self.runs()[0]["text"], "注文は " + new)          # 台帳には、本当に送った文が残る

    def test_rewrite_failure_uses_the_original(self):
        self.add(repeat=HOURS2)
        with patch.object(ai, "rewrite_promo", side_effect=ai.AIError("値段が抜けた")):
            posting.tick()
        self.assertEqual(self.w.tweets[0][1], "宣伝")
        self.assertEqual([(c["use"], c["ok"]) for c in self.q("SELECT use, ok FROM ai_calls")], [("rewrite", 0)])

    def test_rewrite_can_be_off_and_words_are_filled(self):
        store.put("ai_rewrite", False)
        self.add("{曜日}の宣伝 {日付} {時刻}", repeat=HOURS2)
        posting.tick()
        self.assertEqual((self.w.tweets[0][1], self.ai_calls), ("金の宣伝 11/20 12:00", []))

    def test_broken_repeat_does_not_stop_the_others(self):
        bad, good = self.add(repeat="{こわれた"), self.add("次", at=1)
        self.drive(120)
        self.assertEqual((self.post(bad)["state"], self.post(good)["state"]), ("failed", "posted"))
        self.one_press_per_slot()


# ---------------------------------------------------------------- 押したあとの確認
class AfterPress(Base):
    def test_error_after_press_is_looked_up_not_pressed_again(self):
        """12-09 と 12-15 に本当に起きた二重投稿の形：押したあとで確かめられず、10 分後にもう一度押した。"""
        a, b = self.add(), self.add(repeat=HOURS2)
        self.w.fail_after = RuntimeError("確認できませんでした")
        posting.tick(), posting.tick()
        self.assertEqual({r["state"] for r in self.runs()}, {"verifying"})
        self.assertEqual((self.post(a)["state"], self.kids(b)), ("posting", []))
        self.drive(1200)
        self.assertEqual((self.post(a)["state"], self.kids(b)[0]["state"]), ("posted", "posted"))
        self.assertEqual((len(self.w.tweets), len(self.w.claims)), (2, 2))
        self.assertEqual([r["tweet_id"] for r in self.runs()], [t[0] for t in self.w.tweets])

    def test_no_id_is_not_called_posted(self):
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        self.assertEqual((self.post(i)["state"], self.runs(i)[0]["state"]), ("posting", "verifying"))
        self.w.now += 19
        self.assertFalse(posting.post_waiting())
        self.w.now += 1
        self.assertTrue(posting.post_waiting())               # 20 秒後の確認でも、DM などは順番をゆずる
        self.assertTrue(posting.tick())
        self.assertEqual(self.post(i)["state"], "posted")

    def test_absent_twice_is_failed(self):
        i = self.add()
        self.w.lands = False
        self.drive(3600)
        self.assertEqual([round(t - T0) for t in self.w.opened], [0, 20, 180])
        self.assertEqual((self.post(i)["state"], self.post(i)["error"]), ("failed", posting.ABSENT_TEXT))
        self.assertEqual((len(self.w.claims), len(self.events("error"))), (1, 1))

    def test_unread_three_times_asks_the_owner(self):
        a = self.add(repeat=HOURS2)
        self.w.gives_id, self.w.shows = False, "unread"
        self.drive(3600)
        self.assertEqual([round(t - T0) for t in self.w.opened], [0, 20, 180, 900])
        r, k = self.runs(a)[0], self.kids(a)[0]
        self.assertEqual((r["state"], k["state"], k["error"]), ("needs_check", "failed", posting.NEEDS_TEXT))
        self.assertEqual(len(posting.posted_times()), 1)      # 出たかもしれない分は、1 日の数に入れておく
        self.assertTrue(posting.resolve(r["id"], True, "オーナー"))
        self.assertFalse(posting.resolve(r["id"], False))     # 答えは 1 回だけ
        self.assertEqual([(x["state"], x["error"]) for x in self.kids(a)], [("posted", None)])      # 子の行を直す（増やさない）
        self.drive(1800)
        self.assertEqual(len(self.w.claims), 1)

    def test_owner_says_not_posted(self):
        i = self.add()
        self.w.gives_id, self.w.shows = False, "unread"
        self.drive(1000)
        run = self.runs(i)[0]["id"]
        self.assertTrue(posting.resolve(run, False))
        self.assertEqual((self.post(i)["state"], self.post(i)["error"]), ("failed", posting.ABSENT_TEXT))
        self.drive(3600)
        self.assertEqual(len(self.w.claims), 1)               # 「出ていない」でも、勝手に出し直さない

    def test_late_answer_does_not_touch_a_new_reservation(self):
        i = self.add()
        self.w.gives_id, self.w.shows = False, "unread"
        self.drive(1000)
        with real_db() as d:                                  # オーナーが「もう一度予約」を押した
            d.execute("UPDATE posts SET state='scheduled', error=NULL, at=? WHERE id=?", (self.w.now + 500, i))
        posting.resolve(self.runs(i)[0]["id"], False)
        self.assertEqual((self.post(i)["state"], self.post(i)["error"]), ("scheduled", None))

    def test_another_runs_post_is_not_mistaken(self):
        self.add("同じ文")
        posting.tick()
        self.w.now += 25
        self.w.lands = False
        b = self.add("同じ文", at=10)
        with patch.object(FakeBrowser, "find_my_post", lambda s, *a: ("found", self.w.tweets[0][0])):
            self.drive(1200)
        self.assertEqual(self.runs(b)[0]["state"], "needs_check")

    def test_closed_gate_waits_then_asks(self):
        """押したあとに X に断られ続ける：回数を使わずに待ち、2 時間たったら人に聞く。"""
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        self.w.fail_open = browser.Blocked("403")
        self.w.now += 20
        self.assertTrue(posting.tick())
        self.assertEqual((self.runs(i)[0]["looks"], self.runs(i)[0]["state"]), (0, "verifying"))
        self.assertFalse(posting.post_waiting())              # 閉じている間は、ほかの仕事を止めない
        self.drive(2.5 * 3600, 60)
        self.assertEqual((self.runs(i)[0]["state"], self.post(i)["state"]), ("needs_check", "failed"))
        self.assertLessEqual(len(self.w.opened), 5)

    def test_gate_opens_again_in_time(self):
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        self.w.fail_open = browser.Blocked("403")
        self.drive(600)
        self.w.fail_open = None
        self.drive(1800)
        self.assertEqual(self.post(i)["state"], "posted")
        self.assertEqual(health.get("x")["state"], "ok")

    def test_pause_does_not_leave_it_hanging(self):
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        store.put("paused", True)
        self.assertEqual(self.drive(3 * 3600, 60), 0)
        self.assertEqual((len(self.w.opened), self.runs(i)[0]["state"]), (1, "needs_check"))

    def test_close_failure_keeps_posted(self):
        i = self.add()
        with patch.object(FakeBrowser, "__exit__", side_effect=RuntimeError("閉じられない")):
            posting.tick()
        self.assertEqual(self.post(i)["state"], "posted")
        self.drive(1800)
        self.assertEqual(len(self.w.claims), 1)


class Refused(Base):
    """押したのに出ない投稿が続いたら、投稿の門を閉じる（押し直しはしない）。"""
    def refuse(self, text="X が投稿を受けつけませんでした（応答 403）"):
        self.w.lands, self.w.fail_after = False, RuntimeError("x")
        un = browser.Unsure(text)
        un.refused = True
        real = FakeBrowser.post

        def post(s, *a, **k):
            try:
                return real(s, *a, **k)
            except browser.Unsure as e:
                raise (un if self.w.fail_after else e) from e
        p = patch.object(FakeBrowser, "post", post)
        p.start()
        self.addCleanup(p.stop)

    def test_refused_once_closes_the_gate(self):
        ids = [self.add(f"文{n}", at=n * 1800, repeat=HOURS2) for n in range(4)]
        self.refuse()
        self.drive(60)
        self.assertEqual((self.runs(ids[0])[0]["state"], self.runs(ids[0])[0]["refused"], health.get("post")["state"]), ("verifying", 1, "ok"))
        self.drive(300)
        h = health.get("post")
        self.assertEqual((self.runs(ids[0])[0]["state"], h["state"], h["fails"]), ("failed", "rest", 1))
        self.assertIn("403", h["why"])
        self.assertEqual(len(self.w.claims), 1)
        health.ok("x")
        self.assertEqual(health.get("post")["state"], "rest")      # X が開けても、投稿の休みは消えない
        self.drive(9.5 * 3600, 60)
        self.assertLessEqual(len(self.w.claims), 6)                # 断られながら押し続けない（前は 10 時間で 20 回）
        self.one_press_per_slot()
        self.w.lands, self.w.fail_after = True, None
        self.drive(8 * 3600, 60)
        self.assertEqual((health.get("post")["state"], health.get("post")["fails"]), ("ok", 0))
        self.assertGreater(len(self.w.tweets), 1)

    def test_unmarked_needs_two_in_a_row(self):
        a, b, c = self.add("1"), self.add("2", at=1000), self.add("3", at=2000)
        self.w.lands = False
        self.drive(900)
        self.assertEqual((self.post(a)["state"], health.get("post")["state"]), ("failed", "ok"))
        self.w.lands = True
        self.drive(600)
        self.assertEqual(self.post(b)["state"], "posted")
        self.w.lands = False
        self.drive(1000)
        self.assertEqual((self.post(c)["state"], health.get("post")["state"]), ("failed", "ok"))      # あいだに 1 件出ている：続いていない
        self.add("4", at=2600)
        self.drive(400)
        self.assertEqual((health.get("post")["state"], health.get("post")["fails"]), ("rest", 1))

    def test_no_number_does_not_open_the_gate(self):
        """番号の無い「押せた」では、休みの回数を消さない。あとから番号が見つかったら消す。"""
        health.fail("post", "出ない投稿が続きました")
        health.reopen("post")
        self.w.now += 5
        self.w.gives_id = False
        i = self.add()
        posting.tick()
        self.assertEqual(health.get("post")["fails"], 1)
        self.drive(100)
        self.assertEqual((self.post(i)["state"], health.get("post")["state"], health.get("post")["fails"]), ("posted", "ok", 0))

    def test_looks_go_on_while_resting(self):
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        health.fail("post", "受けつけませんでした")
        self.w.now += 25
        self.assertTrue(posting.post_waiting())
        self.assertTrue(posting.tick())
        self.assertEqual((self.post(i)["state"], health.get("post")["state"]), ("posted", "rest"))      # 休みより前に押した分では、休みを消さない

    def test_column_is_added_to_an_old_ledger(self):
        path = os.path.join(store.DATA_DIR, "old.sqlite3")
        with patch.object(store, "DB_PATH", path):
            with real_db() as d:
                d.execute("ALTER TABLE runs DROP COLUMN refused")
            store._ready.discard(path)
            with real_db() as d:
                self.assertIn("refused", [r["name"] for r in d.execute("PRAGMA table_info(runs)")])


# ---------------------------------------------------------------- 押す前の失敗と、全体の故障（門）
class BeforePress(Base):
    def test_layout_rests_short_at_first(self):
        """画面の部品が 1 回出遅れただけなら 20 分。続いたら 2・4・6 時間。"""
        got = []
        for _ in range(5):
            health.close_for(browser.LayoutChanged("変わったようです"), "post")
            got.append(round(health.get("post")["next_at"] - self.w.now))
        self.assertEqual(got, [1200, 7200, 14400, 21600, 21600])
        health.ok("post")
        health.close_for(browser.LayoutChanged("変わったようです"), "post")
        self.assertEqual(round(health.get("post")["next_at"] - self.w.now), 1200)

    def test_one_slow_page_skips_nothing(self):
        for n in range(4):
            self.add(f"文{n}", at=n * 1800, repeat=HOURS2)
        self.w.fail_form = browser.LayoutChanged("変わったようです")
        posting.tick()
        self.w.fail_form = None
        self.drive(5500, 20)
        self.assertEqual(([r["state"] for r in self.runs()], health.get("post")["fails"]), (["posted"] * 4, 0))

    def test_three_tries_with_the_same_text(self):
        i = self.add(repeat=HOURS2)
        self.w.fail_form = RuntimeError("画像をアップロードできませんでした")
        self.drive(3000)
        self.assertEqual([round(t - T0) for t in self.w.opened], [0, 600, 1200])
        self.assertEqual((len(self.ai_calls), self.kids(i)[0]["state"], self.post(i)["state"]), (1, "failed", "scheduled"))
        self.assertEqual(self.w.claims, [])

    def test_retry_keeps_the_text(self):
        self.add(repeat=HOURS2)
        self.w.fail_form = RuntimeError("一時的")
        posting.tick()
        self.w.fail_form = None
        self.drive(700)
        self.assertEqual((self.w.tweets[0][1], len(self.ai_calls)), ("宣伝（言い換え1）", 1))

    def test_global_faults_close_the_gate(self):
        cases = {"Blocked": "x", "NotLoggedIn": "x", "BrowserMissing": "x", "AccountLocked": "x", "LayoutChanged": "post"}
        for name, gate in cases.items():
            with self.subTest(name):
                self.fresh()
                ids = [self.add(f"文{n}", repeat=HOURS2) for n in range(3)]
                self.w.fail_open = getattr(browser, name)("だめ")
                self.drive(1100)
                self.assertEqual((len(self.w.opened), len(self.ai_calls)), (1, 1))          # 1 回で全部が休む・AI も呼ばない
                self.assertIn(health.get(gate)["state"], ("rest", "stopped"))
                self.assertEqual([r["tries"] for r in self.runs()], [0])                   # 予約の失敗には数えない
                self.assertTrue(all(self.post(i)["state"] == "scheduled" for i in ids))
                self.assertFalse(posting.post_waiting())
                self.assertEqual(len(self.events("error")), 1)

    def test_403_for_a_day(self):
        """403 が 1 日続く：X を開くのは数回だけ・予約は進み・知らせは 1 回。"""
        i, once = self.add(repeat=HOURS2), self.add(source="shop:news")
        self.w.fail_open = browser.Blocked("403")
        self.drive(86400, 60)
        self.assertLessEqual(len(self.w.opened), 8)
        self.assertGreater(self.post(i)["at"], self.w.now - 3600)
        self.assertEqual((self.post(once)["state"], self.post(once)["error"]), ("canceled", posting.EXPIRED_TEXT))
        self.assertEqual(len(self.events("error")), 1)
        self.assertLessEqual(len(self.ai_calls), 8)
        self.w.fail_open = None
        self.drive(8 * 3600, 60)
        self.assertGreater(len(self.w.tweets), 0)
        self.assertTrue(any("直りました" in m for m in self.events("info")))
        self.one_press_per_slot()

    def test_rest_survives_a_restart(self):
        self.add()
        self.w.fail_open = browser.Blocked("403")
        posting.tick()
        for _ in range(5):                                    # 落ちて起動し直すのをくり返しても、X へ行かない
            posting.recover()
            self.w.now += 5
            self.assertFalse(posting.tick())
        self.assertEqual(len(self.w.opened), 1)

    def test_missing_image_calls_nothing(self):
        i = self.add(repeat=HOURS2, images=["ない.png"])
        self.drive(5 * 3600, 60)
        self.assertEqual((self.ai_calls, self.w.opened), ([], []))
        self.assertEqual({(k["state"], k["error"]) for k in self.kids(i)}, {("failed", "画像ファイルが見つかりません")})
        self.assertEqual((len(self.runs(i)), len(self.events("error"))), (3, 1))           # 回ごとに 1 度だけ・知らせは初めの 1 回

    def test_post_hold_and_pause_and_layout_gate(self):
        i = self.add()
        for key, on, off in (("post_hold", "見張り", ""), ("paused", True, False)):
            store.put(key, on)
            self.assertFalse(posting.post_waiting())
            self.assertFalse(posting.tick())
            store.put(key, off)
        health.fail("post", "画面が変わった")
        self.assertFalse(posting.tick())
        self.assertEqual((self.post(i)["state"], self.runs()), ("scheduled", []))          # 休みの間は、直す・取り消すがそのままできる
        health.reopen("post")
        self.assertTrue(posting.tick())


# ---------------------------------------------------------------- 上限・遅れ・時計
class LimitAndLate(Base):
    def test_limit(self):
        store.put("max_posts_day", 2)
        a, b, rep, once = self.add("1"), self.add("2"), self.add("定期", at=5, repeat=HOURS2), self.add("3", at=6)
        self.drive(120)
        self.assertEqual((self.post(a)["state"], self.post(b)["state"]), ("posted", "posted"))
        self.assertEqual((self.kids(rep)[0]["state"], self.kids(rep)[0]["error"]), ("failed", posting.LIMIT_TEXT))
        p = self.post(once)
        self.assertEqual((p["state"], logic.fmt_jst(p["at"])), ("scheduled", "11/21 09:00"))
        self.assertFalse(posting.post_waiting())              # 後ろの仕事を止めない
        self.assertEqual((len(self.w.opened), len(self.ai_calls)), (2, 0))
        self.assertFalse((store.get("status") or {}).get("note"))      # 終わっても残る注意書きを書かない
        self.w.now = logic.parse_jst("2026-11-21T00:00")
        self.drive(3600, 60)
        self.assertEqual(len([t for t in self.w.tweets if t[1] == "3"]), 0)      # 日付が変わっても、夜中にまとめて出さない
        self.w.now = logic.parse_jst("2026-11-21T09:00")
        self.drive(60)
        self.assertEqual(self.post(once)["state"], "posted")

    def test_moved_posts_are_spaced_next_morning(self):
        store.put("max_posts_day", 1)
        self.add("先に出た")
        ids = [self.add(f"手{n}", at=60 + n) for n in range(3)]
        self.drive(300)
        self.assertEqual([logic.fmt_jst(self.post(i)["at"]) for i in ids], ["11/21 09:00", "11/21 09:30", "11/21 10:00"])
        ids.append(self.add("手3", at=400))
        self.drive(300)
        self.assertEqual(logic.fmt_jst(self.post(ids[3])["at"]), "11/21 10:30")
        store.put("max_posts_day", 50)
        self.w.now = logic.parse_jst("2026-11-21T08:59")
        self.drive(2 * 3600, 60)
        late = [t[2] for t in self.w.tweets[1:]]
        self.assertEqual(len(late), 4)
        self.assertGreaterEqual(min(b - a for a, b in zip(late, late[1:])), posting.LATE_GAP_SEC - 60)

    def test_shop_news_is_not_kept_until_morning(self):
        """入荷・受付停止は、翌朝には古い：動かさずに期限切れにして知らせる。"""
        store.put("max_posts_day", 1)
        self.add("先に出た")
        shop, hand = self.add("入荷", at=60, source="shop:stock"), self.add("手", at=61)
        self.drive(300)
        self.assertEqual((self.post(shop)["state"], self.runs(shop)[0]["state"]), ("canceled", "expired"))
        self.assertEqual(logic.fmt_jst(self.post(hand)["at"]), "11/21 09:00")
        self.assertTrue(any(f"#{shop} " in m and "上限" in m and "もう一度予約" in m for m in self.events("warn")))

    def test_limit_during_retry(self):
        a = self.add("だめ")
        self.w.fail_form = RuntimeError("一時的")
        posting.tick()
        self.w.fail_form = None
        store.put("max_posts_day", 1)
        self.add("先に出た", at=20)
        self.drive(1200)
        self.assertEqual((self.post(a)["state"], logic.fmt_jst(self.post(a)["at"])), ("scheduled", "11/21 09:00"))
        self.w.now = logic.parse_jst("2026-11-21T09:00")
        self.drive(60)
        self.assertEqual(self.post(a)["state"], "posted")

    def test_deleting_a_reservation_does_not_loosen_the_limit(self):
        store.put("max_posts_day", 1)
        i = self.add(repeat=HOURS2)
        posting.tick()
        with real_db() as d:
            d.execute("DELETE FROM posts WHERE id=? OR parent=?", (i, i))
        self.assertEqual(len(posting.posted_times()), 1)
        self.add("次", at=10)
        self.drive(60)
        self.assertEqual(len(self.w.tweets), 1)

    def test_counts_old_records_once(self):
        with real_db() as d:                                  # 実行の表ができる前の記録：1 回だけの分と、定期の子
            d.execute("INSERT INTO posts(text, at, created, state, done_at) VALUES('x',?,?,'posted',?)", (T0, T0, T0 - 60))
            d.execute("INSERT INTO posts(text, at, created, state, done_at, parent) VALUES('x',?,?,'posted',?,99)", (T0, T0, T0 - 90))
        self.assertEqual(len(posting.posted_times()), 2)
        self.add(), self.add(repeat=HOURS2)
        self.drive(60)
        self.assertEqual(len(posting.posted_times()), 4)      # 子の行と実行を、二重に数えない

    def test_late(self):
        rep = self.add(at=-3 * 86400, repeat=HOURS2)
        shop, sala, hand = (self.add(s or "手", at=-h * 3600 - 60, source=s) for s, h in (("shop:stock", 2), ("sala", 3), (None, 6)))
        self.drive(60)
        self.assertEqual((self.w.opened, [r["state"] for r in self.runs(rep)]), ([], ["skipped"]))
        self.assertGreater(self.post(rep)["at"], self.w.now)
        for i in (shop, sala, hand):
            self.assertEqual((self.post(i)["state"], self.post(i)["error"], self.runs(i)[0]["state"]), ("canceled", posting.EXPIRED_TEXT, "expired"))
        self.assertEqual(self.kids(rep), [])

    def test_late_but_alive_is_spaced(self):
        for n in range(3):
            self.add(f"{n}", at=-5 * 3600 + n)
        on_time = self.add("時刻どおり", at=100)
        self.drive(3000)
        self.assertEqual(self.post(on_time)["state"], "posted")
        late = [t[2] for t in self.w.tweets if t[1] != "時刻どおり"]
        self.assertEqual(len(late), 2)
        self.assertGreaterEqual(late[1] - late[0], posting.LATE_GAP_SEC)

    def test_midnight(self):
        """時計が日付をまたぐ：前の日の分は数えない・押したのが前の日なら、前の日の数。"""
        store.put("max_posts_day", 1)
        self.w.now = logic.parse_jst("2026-11-20T23:59") + 50
        off = self.w.now - T0
        a, b = self.add("前の日", at=off), self.add("次の日", at=off + 15)
        self.w.gives_id = False
        self.drive(300)
        self.assertEqual((self.post(a)["state"], self.post(b)["state"]), ("posted", "posted"))
        self.assertEqual(len(self.w.tweets), 2)
        self.assertEqual(logic.fmt_jst(self.post(a)["done_at"]), "11/20 23:59")

    def test_clock_going_back(self):
        i = self.add(repeat=HOURS2)
        posting.tick()
        self.w.now -= 3600                                    # 時計が戻っても、同じ回は 2 度出ない
        self.drive(3500, 60)
        with real_db() as d:
            d.execute("UPDATE posts SET at=? WHERE id=?", (T0, i))      # 同時の編集などで、予約の時刻が前の回に戻った
        self.drive(600)
        self.assertEqual(len(self.w.tweets), 1)
        self.assertGreater(self.post(i)["at"], self.w.now)


# ---------------------------------------------------------------- どの段で故障しても、1 つの回で押すのは多くて 1 回
class Faults(Base):
    SHAPES = {
        "1回だけ": dict(),
        "定期": dict(repeat=HOURS2),
        "番号が取れない": dict(gives_id=False),
        "押しても出ない": dict(lands=False, repeat=HOURS2),
        "押したあとの例外": dict(fail_after=RuntimeError("確認できません"), repeat=HOURS2),
    }

    def shape(self, name):
        o = dict(self.SHAPES[name])
        i = self.add(repeat=o.pop("repeat", None))
        for k, v in o.items():
            setattr(self.w, k, v)
        return i

    def sweep(self, make):
        """故障の入れどころを 1 つずつ動かして、最後まで回す。make() は (故障の動き) を作る。"""
        total = 0
        for name in self.SHAPES:
            k = 1
            while True:
                self.fresh()
                i = self.shape(name)
                hit = []
                self.w.at, self.w.act = k, make(hit)
                for sec, step in ((60, 20), (1140, 285), (2400, 600)):
                    self.drive(sec, step, check=False)
                if not hit:
                    break
                self.finish(i, f"{name}・{k} 番め（{hit[0]}）で故障")
                k, total = k + 1, total + 1
            self.assertGreater(k, 8, "故障の入れどころが少なすぎる")
        return total

    def finish(self, i, msg):
        self.one_press_per_slot(msg)
        rows = self.runs(i)
        self.assertEqual(len(rows), 1, msg)
        r = rows[0]
        self.assertIn(r["state"], ("posted", "failed", "needs_check", "skipped", "expired"), msg)      # 途中のまま残らない
        if self.w.tweets:
            self.assertIn(r["state"], ("posted", "needs_check"), msg)            # 出たものを「失敗」と言わない
        else:
            self.assertNotEqual(r["state"], "posted", msg)                       # 出ていないものを「投稿した」と言わない
        p, want = self.post(i), {"posted": "posted", "failed": "failed", "needs_check": "failed"}.get(r["state"])
        if r["rep"]:
            self.assertEqual((p["state"], p["at"] > self.w.now), ("scheduled", True), msg)      # 定期は止まらない
            self.assertEqual([k["state"] for k in self.kids(i)], [want] if want else [], msg)
        else:
            self.assertEqual(p["state"], want or "canceled", msg)
        self.assertLessEqual(len(self.ai_calls), 1 if r["rep"] else 0, msg)

    def once(self, exc):
        def make(hit):
            def act(name, busy):
                if not hit:
                    hit.append(name)
                    raise exc("故障")
            return act
        return make

    def test_process_dies_at_every_point(self):
        self.assertGreater(self.sweep(self.once(Died)), 60)

    def test_error_at_every_point(self):
        self.sweep(self.once(sqlite3.OperationalError))

    def test_database_stays_broken_for_a_while(self):
        def make(hit):
            def act(name, busy):                              # 台帳に、続けて 6 回書けない
                if name == "書く前" and len(hit) < 6:
                    hit.append(name)
                    raise sqlite3.OperationalError("disk I/O error")
            return act
        self.sweep(make)

    def test_real_process_killed(self):
        """本物のプロセスを、その場で終わらせる（後始末なし）。"""
        code = """if 1:
            import os, sys
            sys.path.insert(0, sys.argv[1])
            from xbot import posting, store
            stage = sys.argv[2]
            def die(name):
                if name == stage: os._exit(9)
            class B:
                def __enter__(s): return s
                def __exit__(s, *e): die('close')
                def post(s, text, images, dry, before_send=None):
                    die('form')
                    assert before_send()
                    die('before-click')
                    open(os.path.join(store.DATA_DIR, 'pressed'), 'a').write('x')
                    die('clicked')
                    return {'shot': None, 'tweet_id': '1'}
            posting.Browser = B
            posting.tick()
        """
        for stage, want in (("form", "waiting"), ("before-click", "verifying"), ("clicked", "verifying"), ("close", "posted")):
            with self.subTest(stage):
                self.fresh()
                with real_db() as d:
                    import datetime
                    real_now = datetime.datetime.now().timestamp()
                    i = d.execute("INSERT INTO posts(text, at, created) VALUES('x',?,?)", (real_now, real_now)).lastrowid
                pr = subprocess.run([sys.executable, "-c", code, str(ROOT / "xbot"), stage], env=dict(os.environ, XBOT_DATA_DIR=store.DATA_DIR), capture_output=True, text=True,
                                    cwd=store.DATA_DIR)
                self.assertEqual(pr.returncode, 9, pr.stdout + pr.stderr[-500:])
                self.w.now = real_now + 5
                posting.recover()
                self.assertEqual(self.runs(i)[0]["state"], want)

    def test_crash_loop_is_bounded(self):
        """準備の途中で毎回落ちる：3 回でやめる（X を開き続けない）。"""
        i = self.add(repeat=HOURS2)

        def act(name, busy):
            if name == "form":
                raise Died()
        for _ in range(10):
            self.w.at, self.w.act = 1, act
            try:
                posting.tick()
            except Died:
                self.w.act = None
                posting.recover()
            self.w.now += 20
        self.assertEqual((len(self.w.opened), self.runs(i)[0]["state"], self.post(i)["state"]), (3, "failed", "scheduled"))


# ---------------------------------------------------------------- 途中で割りこむ操作
class Interrupts(Base):
    def sweep(self, op, check, **shape):
        """台帳に書いている瞬間をのぞく、どの段でも操作を割りこませる。"""
        k = 1
        while True:
            self.fresh()
            i, hit = self.add("元の文", **shape), {}
            self.w.gives_id = False

            def act(name, busy):
                if not busy and not hit:
                    hit.update(name=name, claimed=len([r for r in self.runs() if r["submit_at"]]))      # もう「押した」と書いてあるか
                    hit["res"] = op(i)
            self.w.at, self.w.act = k, act
            posting.tick()
            if not hit:
                break
            self.w.act = None
            check(i, hit)
            self.one_press_per_slot(str(hit))
            k += 1
        self.assertGreater(k, 5)

    def test_cancel(self):
        for shape in (dict(), dict(repeat=HOURS2)):
            def check(i, hit):
                self.drive(1800, 200)
                if hit["claimed"]:
                    self.assertEqual((hit["res"], len(self.w.tweets)), ("pressed", 1), hit)
                else:
                    self.assertEqual((hit["res"], self.w.tweets), ("canceled", []), hit)       # 「取り消しました」と言ったら、出ない
                    self.assertEqual({r["state"] for r in self.runs(i)} - {"canceled"}, set(), hit)
                if shape or not hit["claimed"]:
                    self.assertEqual(self.post(i)["state"], "canceled", hit)                   # 定期の取り消しが、元に戻らない
            self.sweep(posting.cancel, check, **shape)

    def test_cancel_from_old_programs(self):
        """Sala など、予約の行を直接「取り消し」にするもの。"""
        def op(i):
            with real_db() as d:
                return d.execute("UPDATE posts SET state='canceled' WHERE id=? AND state='scheduled'", (i,)).rowcount

        def check(i, hit):
            self.drive(1800, 200)
            if hit["res"] and not hit["claimed"]:
                self.assertEqual(self.w.tweets, [], hit)
            self.assertEqual(self.post(i)["state"], "canceled" if hit["res"] else "posted", hit)
        for shape in (dict(), dict(repeat=HOURS2)):
            self.sweep(op, check, **shape)

    def test_delete(self):
        def op(i):
            with real_db() as d:
                d.execute("DELETE FROM posts WHERE id=?", (i,))

        def check(i, hit):
            self.drive(1800, 200)
            self.assertEqual(len(self.w.tweets), hit["claimed"], hit)
            self.assertFalse([r for r in self.runs() if r["state"] in ("waiting", "preparing", "submitting", "verifying")], hit)
        self.sweep(op, check, repeat=HOURS2)

    def test_edit_text(self):
        def op(i):
            with real_db() as d:
                d.execute("UPDATE posts SET text='直した文' WHERE id=?", (i,))

        def check(i, hit):
            self.drive(1800, 200)
            self.assertEqual(len(self.w.tweets), 1, hit)
            self.assertEqual(self.w.tweets[0][1].startswith("直した文"), not hit["claimed"], hit)
        self.sweep(op, check, repeat=HOURS2)

    def test_edit_schedule(self):
        def op(i):
            with real_db() as d:
                d.execute("UPDATE posts SET repeat=?, at=? WHERE id=?", (json.dumps({"type": "daily", "time": "21:00"}), T0 + 9 * 3600, i))

        def check(i, hit):
            self.drive(1800, 200)
            if not hit["claimed"] and self.runs(i):
                self.assertEqual((self.w.tweets, self.runs(i)[0]["state"]), ([], "canceled"), hit)       # 時刻を変えたら、前の回は出さない
            self.assertEqual((self.post(i)["state"], self.post(i)["at"]), ("scheduled", T0 + 9 * 3600), hit)
        self.sweep(op, check, repeat=HOURS2)

    def test_pause_dry_hold(self):
        for key, on, off in (("paused", True, False), ("post_hold", "見張りが止めた", ""), ("dry_run", True, False)):
            for shape in (dict(), dict(repeat=HOURS2)):
                def check(i, hit):
                    self.assertEqual(len(self.w.claims), hit["claimed"], (key, hit))          # 押す前に止めたら、押さない
                    if key == "dry_run":
                        self.drive(1800, 200)
                        self.assertEqual(len(self.w.claims), hit["claimed"], (key, hit))
                        return
                    self.drive(600, 200)
                    self.assertEqual(len(self.w.claims), hit["claimed"], (key, hit))
                    store.put(key, off)
                    self.drive(1800, 200)
                    self.assertEqual(len(self.w.tweets), 1, (key, hit))                       # 再開したら、同じ文で 1 回だけ
                    self.assertLessEqual(len(self.ai_calls), 1)
                self.sweep(lambda i: store.put(key, on), check, **shape)

    def test_stop_signal(self):
        def op(i):
            control.stop.set()

        def check(i, hit):
            self.assertEqual(len(self.w.claims), hit["claimed"], hit)
            control.stop.clear()
            posting.recover()
            self.drive(1800, 200)
            self.assertEqual(len(self.w.tweets), 1, hit)
        self.sweep(op, check)

    def test_cancel_then_retry_is_a_new_run(self):
        i = self.add()
        self.w.fail_form = RuntimeError("一時的")
        posting.tick()
        self.assertEqual(posting.cancel(i), "canceled")
        self.assertEqual((posting.cancel(i), posting.cancel(999)), ("none", "none"))
        self.w.fail_form = None
        with real_db() as d:
            d.execute("UPDATE posts SET state='scheduled' WHERE id=?", (i,))       # 時刻が同じままでも、押していない回なら出せる
        self.drive(60)
        self.assertEqual(([r["state"] for r in self.runs(i)], self.post(i)["state"], len(self.w.tweets)), (["canceled", "posted"], "posted", 1))

    def test_pressed_slot_is_never_reused(self):
        i = self.add()
        posting.tick()
        with real_db() as d:
            d.execute("UPDATE posts SET state='scheduled' WHERE id=?", (i,))       # 押した回の時刻のまま、予約に戻された
        self.drive(600)
        self.assertEqual((len(self.w.tweets), self.post(i)["state"]), (1, "posted"))


# ---------------------------------------------------------------- 起動時の片づけ・ループ
class Restart(Base):
    def test_old_rows_left_as_posting(self):
        """前の版が「投稿中」のまま残した予約：定期は次の回へ・その回は人に聞く・出し直さない。"""
        rep, once = self.add(repeat=HOURS2, at=-60, state="posting"), self.add(at=-60, state="posting")
        store.update_status(note="今日の投稿は上限（50件）に達したため、明日に回します")
        posting.recover()
        posting.recover()                                     # 2 回呼んでも同じ
        self.assertEqual((self.post(rep)["state"], self.post(rep)["at"] > T0), ("scheduled", True))
        self.assertEqual([(k["state"], k["error"]) for k in self.kids(rep)], [("failed", posting.NEEDS_TEXT)])
        self.assertEqual((self.post(once)["state"], self.post(once)["error"]), ("failed", posting.NEEDS_TEXT))
        self.assertEqual([r["state"] for r in self.runs()], ["needs_check"] * 2)
        self.assertEqual(store.get("status")["note"], "")
        self.drive(1800)
        self.assertEqual(self.w.claims, [])
        for r in self.runs():
            posting.resolve(r["id"], True)
        self.assertEqual((self.kids(rep)[0]["state"], self.post(once)["state"]), ("posted", "posted"))
        self.drive(7200, 60)
        self.assertEqual(len(self.w.tweets), 1)               # 次の回は、ふつうに出る

    def test_down_for_hours_while_looking(self):
        i = self.add()
        self.w.gives_id = False
        posting.tick()
        self.w.now += 5 * 3600                                # 見に行く前に、5 時間止まっていた
        posting.recover()
        self.drive(60)
        self.assertEqual(self.post(i)["state"], "posted")


class Loop(Base):
    def setUp(self):
        super().setUp()
        self.did = []
        for x in (patch.object(worker.dm, "tick", lambda s: self.did.append("dm")), patch.object(worker.checks, "routines", lambda s: self.did.append("check")),
                  patch.object(worker.xlogin.MANAGER, "active", lambda: False)):
            x.start()
            self.p.append(x)

    def test_post_first_then_others(self):
        self.add("1"), self.add("2")
        worker.step(), worker.step()
        self.assertEqual((len(self.w.tweets), self.did), (2, []))
        worker.step()
        self.assertEqual(self.did, ["dm", "check"])

    def test_look_comes_between_dm_and_check(self):
        """DM のあいだに 20 秒後の確認の時刻が来たら、見回りより先に確認する。"""
        self.add()
        self.w.gives_id = False
        worker.step()

        def slow_dm(s):
            self.did.append("dm")
            self.w.now += 30
            self.assertTrue(posting.post_waiting())           # DM は区切りごとにこれを見て、切り上げる
        with patch.object(worker.dm, "tick", slow_dm):
            worker.step()
        self.assertEqual(self.did, ["dm"])
        worker.step()
        self.assertEqual(self.runs()[0]["state"], "posted")

    def test_broken_posting_does_not_stop_the_others(self):
        with patch.object(posting, "tick", side_effect=RuntimeError("だめ")):
            worker.step()
        self.assertEqual(self.did, ["dm", "check"])
        self.assertTrue(any("つまずきました" in m for m in self.events("error")))

    def test_same_stumble_three_times_closes_the_gate(self):
        with patch.object(posting, "tick", side_effect=RuntimeError("だめ")):
            worker.step(), worker.step()
            self.assertEqual(health.get("post")["state"], "ok")
            worker.step()
            h = health.get("post")
            self.assertEqual((h["state"], h["fails"]), ("rest", 1))
            self.assertIn("だめ", h["why"])
            for _ in range(5):
                self.w.now += 20
                worker.step()
            self.assertEqual((health.get("post")["fails"], health.get("post")["next_at"]), (1, h["next_at"]))      # 休みを、のばし続けない
        self.assertEqual(self.did.count("dm"), 8)
        self.w.now = h["next_at"] + 1
        self.add(at=self.w.now - T0)
        worker.step()
        self.assertEqual((len(self.w.tweets), health.get("post")["state"]), (1, "ok"))
        for _ in range(2):                                    # うまくいったら、数え直し
            with patch.object(posting, "tick", side_effect=RuntimeError("だめ")):
                worker.step(), worker.step()
            worker.step()
        self.assertEqual(health.get("post")["state"], "ok")

    def test_paused_only_tidies(self):
        i = self.add(at=-7 * 3600)
        store.put("paused", True)
        worker.step()
        self.assertEqual((self.did, self.w.opened, self.post(i)["state"]), ([], [], "canceled"))

    def test_window_failure_keeps_posting(self):
        i = self.add()

        def wait(sec):
            if sec == 1:                                                               # 窓口を開き直すまでの 1 秒
                return
            self.w.now += worker.WINDOW_RETRY_SEC
            if len(calls) > worker.WINDOW_TRIES:
                control.stop.set()
        calls = []

        def serve():
            calls.append(1)
            if len(calls) <= worker.WINDOW_TRIES:
                raise OSError(48, "Address already in use")
        with patch.object(worker.xlogin, "serve", serve), patch.object(control.stop, "wait", wait), patch.object(worker.signal, "signal"):
            worker.main()
        self.assertEqual((self.post(i)["state"], len(calls), health.get("login")["state"]), ("posted", worker.WINDOW_TRIES + 1, "ok"))
        self.assertTrue([e for e in self.q("SELECT msg FROM events") if "窓口が止まりました" in e["msg"]])
        self.assertIsNone(store.get("status")["pid"])
        self.assertEqual(Path(store.DATA_DIR, worker.LOCK_NAME).read_text(), "")            # 終わったら、古い番号を残さない

    def test_window_waits_for_the_old_worker_to_leave(self):
        """入れ替えの直後、前の常駐が閉じきるまでの数秒は、止まったと知らせない。"""
        busy = [OSError(48, "Address already in use")] * 3 + [None]
        with patch.object(worker.xlogin, "serve", side_effect=busy) as serve, patch.object(control.stop, "wait", lambda sec: None):
            self.assertTrue(worker.open_window())
        self.assertEqual((serve.call_count, health.get("login")["state"]), (4, "ok"))
        self.assertFalse([e for e in self.q("SELECT msg FROM events") if "窓口" in e["msg"]])

    def test_heartbeat_says_what_and_since_when(self):
        control.beat("dm")
        self.w.now += 50
        control.beat("dm")
        st = store.get("status")
        self.assertEqual((st["doing"], st["heartbeat"] - st["doing_at"]), ("dm", 50))

    def test_ai_post_waits_for_the_gate(self):
        s = dict(store.get_all(), ai_posts_per_day=1, ai_plan={"day": logic.jst_day_start(T0), "n": 1, "hours": "9-23", "times": [T0 - 5], "done": []})
        with patch.object(ai, "write_post", return_value=("ふつうの投稿", 0.01)) as wp:
            health.fail("x", "403")
            self.assertIsNone(posting.ai_tick(s, rnd=random.Random(1)))
            wp.assert_not_called()                            # 出せないときは、AI を呼ばない
            health.ok("x")
            self.assertIsNotNone(posting.ai_tick(s, rnd=random.Random(1)))
        posting.tick()
        self.assertEqual(self.w.tweets[0][1], "ふつうの投稿")


class Records(Base):
    def test_same_record_is_counted_not_repeated(self):
        for _ in range(500):                                  # 2 つの失敗が交互に続いても、大事な記録を押し出さない
            store.log("error", "login", "ログインしていません")
            store.log("info", "dm", "確認しました")
        rows = self.q("SELECT kind, n FROM events ORDER BY id")
        self.assertEqual([(r["kind"], r["n"]) for r in rows], [("login", 500), ("dm", 500)])
        self.w.now += store.SAME_SEC + 1
        store.log("error", "login", "ログインしていません")
        self.assertEqual(len(self.events("error")), 2)        # 間があいたら、新しい出来事として知らせる

    def test_handoff_is_never_merged(self):
        for _ in range(3):
            store.log("warn", "handoff", "未対応の DM が 1 件増えました")
            self.w.now += 60
        self.assertEqual([r["n"] for r in self.q("SELECT n FROM events WHERE kind='handoff'")], [1, 1, 1])

    def test_a_failure_that_goes_on_is_told_every_six_hours(self):
        for _ in range(24 * 12):                              # 5 分おきに 24 時間
            store.log("error", "loop", "つまずきました")
            self.w.now += 300
        self.assertEqual([r["n"] for r in self.q("SELECT n FROM events ORDER BY id")], [72] * 4)

    def test_kept_by_days(self):
        store.log("info", "post", "古い")
        store.log("error", "post", "だいじ")
        self.w.now += 15 * 86400
        store.log("info", "x", "いま")
        self.assertEqual((self.events("info"), self.events("error")), (["いま"], ["だいじ"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
