"""DM の自動返信（dm.py）・チャットの画面（dmpage.py）・ログインの窓口（xlogin.py）。X にはつながない。
画面は、作りを写した小さな HTML を手元の WebKit に入れて確かめる（部品は test_xbot_browser.py のもの）。"""
import datetime
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "xbot"), HERE]
from test_xbot_browser import NAV, Clock, Data, Screen  # noqa: E402
from xbot import ai, control, dm, dmpage, health, store, xlogin  # noqa: E402
from xbot import browser as B  # noqa: E402
from xbot.browser import AccountLocked, Blocked, Canceled, LayoutChanged, NotLoggedIn, Unsure  # noqa: E402

NAME, WORDS = "山田たろう", "値段を教えてください"


def put(kv):
    for k, v in kv.items():
        store.put(k, v)


def ago(sec):
    return datetime.datetime.fromtimestamp(time.time() - sec, datetime.timezone.utc).isoformat()


def m(key, text=WORDS, mine=False, sec=300, kind="text"):
    return {"key": key, "kind": kind, "text": text if kind == "text" else "", "mine": mine, "at": ago(sec) if sec is not None else None}


def th(*msgs, start=True):
    return dmpage.Thread(msgs=list(msgs), who=NAME, start=start, first_mine=msgs[0]["mine"])


class Decide(unittest.TestCase):
    def go(self, t, conv=None, **kw):
        a = {"now": time.time(), "fresh_since": None, "rule": None, "sent": set(), "cooling": False, "full": False, "replied_before": False, **kw}
        return dm.decide(t, conv or {}, **a)[0]

    def test_ordinary_question(self):
        self.assertEqual(self.go(th(m("1"))), "reply")
        self.assertEqual(self.go(th(m("1"), m("2", "はい", mine=True), m("3")), {"last_key": "2"}, sent={"2"}, replied_before=True), "reply")

    def test_never_guess(self):
        self.assertEqual(self.go(th(m("1", kind="other"))), "item")
        self.assertEqual(self.go(th(m("1", sec=90000))), "item")
        self.assertEqual(self.go(th(m("1", sec=None))), "item")
        self.assertEqual(self.go(th(m("1", sec=None)), fresh_since=time.time() - 600), "reply")
        self.assertEqual(self.go(th(m("1")), cooling=True), "item")
        self.assertEqual(self.go(th(m("1")), full=True), "item")

    def test_people_first(self):
        hand = th(m("1"), m("2", "担当です", mine=True), m("3"))
        self.assertEqual(self.go(hand), "human")                                       # はじめて見る会話に、人の返事がある
        self.assertEqual(self.go(hand, {"last_key": "1"}, replied_before=True), "human")
        self.assertEqual(self.go(th(m("1"), m("2", "担当です", mine=True)), {"last_key": "1"}), "human")
        for owner in ("human", "handoff", "stopped"):
            self.assertEqual(self.go(th(m("1")), {"owner": owner}), "item", owner)
        old = {"owner": "human", "until": time.time() - 5, "last_key": "2"}
        self.assertEqual(self.go(hand, old), "reply")                                  # 期限がすぎたら、自動に戻る
        back = {"owner": "auto", "until": time.time() - 60, "last_key": "1"}            # 「自動返信に戻す」を押す前の、手の返事は数えない
        self.assertEqual(self.go(hand, back), "reply")
        self.assertEqual(self.go(th(m("1"), m("2", "担当です", mine=True, sec=5), m("3", sec=2)), back), "human")
        self.assertEqual(self.go(th(m("1", "お知らせです", mine=True), m("2"))), "item")  # お店から話しかけた会話
        self.assertEqual(self.go(th(m("1", "お知らせです", mine=True))), "none")

    def test_stop_and_trouble(self):
        for t in ("停止", "ストップ！", "やめて。", "自動返信を止めてください", "もう送ってこないで", "STOP"):
            self.assertEqual(self.go(th(m("1", t))), "stop", t)
        for t in ("返金してください", "まだですか？", "昨日払いました", "詐欺ですか", "ログインできません", "注文をキャンセルしたい", "届かないんですが"):
            self.assertEqual(self.go(th(m("1", t))), "handoff", t)
        for t in ("値段はいくらですか", "停止中のアカウントでも頼めますか", "おすすめを教えて", "こんにちは"):
            self.assertNotEqual(self.go(th(m("1", t))), "stop", t)
        self.assertEqual(self.go(th(m("1", "停止")), {"owner": "human"}), "stop")
        self.assertEqual(self.go(th(m("1")), rule={"kind": "handoff", "name": "x"}), "handoff")

    def test_stop_and_trouble_in_any_new_message(self):
        ask = m("9", "お願いします", sec=5)
        self.assertEqual(self.go(th(m("1", "停止"), ask)), "stop")
        self.assertEqual(self.go(th(m("1", "止めてください"), m("2", kind="other"))), "stop")
        self.assertEqual(self.go(th(m("1", "停止", sec=90000), m("2", sec=90000))), "stop")
        self.assertEqual(self.go(th(m("0"), m("1", "停止"), m("2", "わかりました", mine=True)), {"last_key": "0"}), "stop")   # 最後が自分側でも
        self.assertEqual(self.go(th(m("1", "停止"), m("2", "はい", mine=True), ask), {"last_key": "2"}, sent={"2"}, replied_before=True), "reply")   # もう見た停止
        self.assertEqual(self.go(th(m("1", "停止"), ask), {"last_key": "消えた番号"}), "stop")
        self.assertEqual(self.go(th(m("1", "停止"), ask), {"until": time.time() - 60}), "reply")            # 「自動に戻す」より前の停止は数えない
        self.assertEqual(self.go(th(m("1", "停止", sec=None), ask), {"until": time.time() - 60}), "stop")   # いつか分からなければ数える
        self.assertEqual(self.go(th(m("1", "昨日払ったのに届きません"), ask)), "handoff")
        self.assertEqual(self.go(th(m("1", "返金してください"), m("2", kind="other"))), "handoff")
        self.assertEqual(self.go(th(m("1", "返金してください", sec=200000))), "handoff")
        self.assertEqual(self.go(th(m("1", "返金してください"), m("2", "しました", mine=True), ask), {"last_key": "2"}, sent={"2"}, replied_before=True), "reply")

    def test_seen_message_is_never_answered(self):
        self.assertEqual(self.go(th(m("1")), seen=True), "none")
        self.assertEqual(self.go(th(m("1")), {"last_key": "1"}), "none")
        self.assertEqual(self.go(th(m("1"), m("2")), {"last_key": "1"}), "reply")


class FakePage:
    """決めた会話を返すチャットの画面。"""
    sig = staticmethod(lambda t: "s" + "".join(x["key"] for x in t["msgs"]))

    def __init__(self, chats=(), requests=(), state="ok", error=None, send=None, req_state=None):
        self.chats, self.reqs, self.state, self.error, self.on_send = dict(chats), dict(requests), state, error, send
        self.sent, self.opened, self.accepted, self.n, self.tries = [], [], [], 0, 0

    def __call__(self, *a, **k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def open_inbox(self, requests=False, wait=25):
        self.tries += 1
        if self.error:
            raise self.error
        return ("ok" if self.reqs else "empty") if requests else self.state

    def rows(self, limit, most=0, until=None):
        rows = [{"key": k, "sig": self.sig(t), "unread": bool(t.get("unread"))} for k, t in self.chats.items()]
        n = limit
        while until and n < min(most, len(rows)) and not until(rows[n - 1]):
            n += 1
        return rows[:n]

    def request_keys(self):
        return [k for k in self.reqs if k not in self.accepted]

    def open_chat(self, key):
        self.opened.append(key)
        t = self.chats[key]
        if isinstance(t.get("err"), Exception):
            raise t["err"]
        return t

    def accept(self, key):
        self.accepted.append(key)
        return self.reqs[key]

    def send(self, text, last_key, dry=False, before_send=None):
        if dry:
            self.sent.append(("dry", text))
            return None
        if self.on_send == "changed":
            raise dmpage.Changed()
        if not before_send():
            raise Canceled("止められました")
        self.sent.append((last_key, text))
        if self.on_send == "unsure":
            raise Unsure("わからない")
        self.n += 1
        key = f"mine{self.n}"
        for t in list(self.chats.values()) + list(self.reqs.values()):
            if t["msgs"][-1]["key"] == last_key:
                t["msgs"].append(m(key, text, mine=True, sec=0))
        return key


class Run(Data):
    def setUp(self):
        super().setUp()
        control.stop.clear()
        control.login_wanted.clear()
        put({"dm_enabled": True, "dry_run": False, "paused": False, "ai_reply": True})
        health.ok("dm")
        store.update_status(dm_look_done=True)
        self.answer = {"action": "reply", "text": "50円からです", "reason": ""}
        for p in (patch.object(ai, "enabled", lambda: True), patch.object(ai, "write_reply", self.write), patch.object(control.stop, "wait", lambda *a: False),
                  patch.object(dm.posting, "post_waiting", lambda: False)):
            p.start()
            self.patches.append(p)
        self.asked = []

    def write(self, persona, facts, text, who, must, history=None):
        self.asked.append((text, must, len(history)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer, 0.1

    def go(self, page, fn=None, **kw):
        with patch.object(dm, "DMPage", page):
            return (fn or dm.run)(store.get_all(), **kw)

    def rows(self, sql, *a):
        with store.db() as d:
            return [tuple(r) for r in d.execute(sql, a)]

    def conv(self, key):
        return dm._conv(key)

    def test_replies_once(self):
        p = FakePage({"c1": th(m("1"))})
        c = self.go(p)
        self.assertEqual((c["replied"], len(p.sent)), (1, 1))
        self.assertIn(dm.AUTO_NOTE, p.sent[0][1])                                      # はじめの返事には、自動だと書く
        for _ in range(3):
            self.go(p)
        self.assertEqual(len(p.sent), 1)
        self.assertEqual(self.conv("c1")["owner"], "auto")
        self.assertEqual(self.rows("SELECT key FROM dm_sent"), [("mine1",)])
        opened = len(p.opened)
        self.go(p)
        self.assertEqual(len(p.opened), opened)                                        # 動きがなければ、もう開かない

    def test_second_message(self):
        put({"reply_cooldown_hours": 0})
        p = FakePage({"c1": th(m("1"))})
        self.go(p)
        p.chats["c1"]["msgs"].append(m("5", "もう一つ聞きたいです", sec=1))
        self.go(p)
        self.assertEqual(len(p.sent), 2)
        self.assertNotIn(dm.AUTO_NOTE, p.sent[1][1])

    def test_unsure_is_never_sent_again(self):
        p = FakePage({"c1": th(m("1"))}, send="unsure")
        c = self.go(p)
        self.assertEqual((c["handoff"], self.conv("c1")["owner"]), (1, "handoff"))
        p.chats["c1"]["msgs"][0]["text"] += "。"
        self.go(p)
        with store.db() as d:
            d.execute("UPDATE dm_convs SET sig=NULL, owner='auto'")
        self.go(p)
        self.assertEqual(len(p.sent), 1)

    def test_stopped_in_the_middle_goes_to_a_person(self):
        dm._claim("c1", m("1"), None, NAME)                                            # 権利を取ったところで常駐が落ちた
        p = FakePage({"c1": th(m("1"))})
        c = self.go(p)
        self.assertEqual((p.sent, c["handoff"], self.conv("c1")["owner"]), ([], 1, "handoff"))

    def test_changed_is_read_again(self):
        p = FakePage({"c1": th(m("1"))}, send="changed")
        self.assertEqual(self.go(p)["again"], 1)
        self.assertEqual(self.rows("SELECT * FROM replied"), [])
        p.on_send = None
        self.assertEqual(self.go(p)["replied"], 1)

    def test_canceled_just_before(self):
        def off(*a, **k):
            put({"dm_enabled": False})
            return self.answer, 0
        p = FakePage({"c1": th(m("1"))})
        with patch.object(ai, "write_reply", off):
            c = self.go(p)
        self.assertEqual((p.sent, c["yielded"], self.rows("SELECT * FROM replied")), ([], True, []))

    def test_first_time_only_looks(self):
        store.update_status(dm_look_done=False)
        p = FakePage({"c1": th(m("1")), "c2": th(m("2", "返金してください")), "c3": th(m("3"), m("4", "はい", mine=True))}, {"r1": th(m("9"))})
        c = self.go(p)
        self.assertEqual((p.sent, p.accepted, c["look"], c["items"], c["handoff"]), ([], [], True, 1, 1))
        self.assertEqual(self.conv("c3")["owner"], "human")                            # 人が返していた会話には入らない
        c = self.go(p)
        self.assertEqual((c["look"], len(p.accepted), len(p.sent)), (False, 1, 1))     # 次からは返す（リクエストの分だけ）
        with store.db() as d:
            d.execute("UPDATE health SET last_ok=? WHERE name='dm'", (time.time() - 4 * 86400,))
        self.assertTrue(self.go(p)["look"])                                            # 長く止まっていたら、また見るだけから

    def test_ai_failure_goes_to_a_person(self):
        self.answer = ai.AIError("だめ", 0.2)
        with store.db() as d:
            d.execute("INSERT INTO rules(name, kind, keywords, reply, created) VALUES('値段','reply','値段','決まった文',0)")
        p = FakePage({"c1": th(m("1"))})
        c = self.go(p)
        self.assertEqual((p.sent, c["handoff"]), ([], 1))
        self.assertEqual(self.rows("SELECT use, ok, yen FROM ai_calls"), [("dm", 0, 0.2)])

    def test_dry_run_leaves_no_trace(self):
        put({"dry_run": True})
        p = FakePage({"c1": th(m("1"))}, {"r1": th(m("9"))})
        self.go(p)
        self.assertEqual((p.sent[0][0], p.accepted, self.rows("SELECT * FROM replied")), ("dry", [], []))
        put({"dry_run": False})
        self.assertEqual(self.go(p)["replied"], 2)

    def test_stop_word(self):
        p = FakePage({"c1": th(m("1", "停止"))})
        self.go(p)
        p.chats["c1"]["msgs"].append(m("2"))
        self.go(p)
        self.assertEqual((p.sent, self.conv("c1")["owner"], len(self.rows("SELECT * FROM dm_items"))), ([], "stopped", 1))

    def test_log_has_no_names(self):
        p = FakePage({"conv-secret": th(m("1")), "c2": th(m("2", "返金してください"))}, {"r1": th(m("9"))})
        self.go(p)
        text = "\n".join(self.events())
        for secret in (NAME, WORDS, "返金してください", "conv-secret", "50円"):
            self.assertNotIn(secret, text)
        self.assertIn("要対応の DM", text)

    def test_yields_to_posts_and_login(self):
        p = FakePage({"c1": th(m("1")), "c2": th(m("2"))})
        self.assertTrue(self.go(p, yield_to_post=lambda: bool(p.opened))["yielded"])
        self.assertEqual(p.opened, ["c1"])
        control.login_wanted.set()
        self.assertEqual((self.go(p)["yielded"], p.opened), (True, ["c1"]))

    # ------------------------------------------------ 続けて送られた文
    def test_stop_or_refund_followed_by_another_message(self):
        ask = "お願いします"
        p = FakePage({"c1": th(m("1", "停止"), m("2", ask)), "c2": th(m("3", "昨日払ったのに届きません"), m("4", ask)),
                      "c3": th(m("5", "自動返信を止めてください"), m("6", kind="other")), "c4": th(m("7", "停止"), m("8", "返金もしてください"), m("9", ask))})
        c = self.go(p)
        self.assertEqual((p.sent, c["handoff"]), ([], 2))
        self.assertEqual([self.conv(k)["owner"] for k in ("c1", "c2", "c3", "c4")], ["stopped", "handoff", "stopped", "stopped"])
        self.assertEqual(self.rows("SELECT conv, msg_key FROM dm_items ORDER BY conv"), [("c1", "2"), ("c3", "6")])      # 停止のあとの文も、だまって捨てない
        got = dict(self.rows("SELECT conv, snippet FROM handoffs"))
        self.assertIn("払った", got["c2"])                                              # 一覧には、お金の文のほうが見える
        self.assertIn("返金", got["c4"])
        p.chats["c3"]["msgs"].append(m("10", ask))
        self.go(p)
        self.assertEqual(p.sent, [])

    def test_handoff_rule_in_an_earlier_message(self):
        with store.db() as d:
            d.execute("INSERT INTO rules(name, kind, keywords, reply, created) VALUES('口座','handoff','口座','担当が確かめます',0)")
        p = FakePage({"c1": th(m("1", "口座を変えました"), m("2", "お願いします")), "c2": th(m("3", "口座を変えました", sec=200000)),
                      "c3": th(m("4", "口座の件です"), m("5", "担当です", mine=True), m("6", "口座はどこですか"))})
        c = self.go(p)
        self.assertEqual((c["handoff"], [k for k, _ in p.sent]), (3, ["2"]))            # 決まった文も、古い文・人が話している会話には送らない

    def test_stop_that_slipped_in_just_before_the_reply(self):
        p = FakePage({"c1": th(m("1"))})
        self.go(p)
        p.chats["c1"]["msgs"].insert(1, m("2", "停止"))                                 # 送る直前の見直しと、送った文のあいだに入った
        self.go(p)
        self.assertEqual((len(p.sent), self.conv("c1")["owner"]), (1, "stopped"))
        for key, words, table in (("c2", "もう一つ聞きたいです", "dm_items"), ("c3", "返金してください", "handoffs")):
            p = FakePage({key: th(m("1"))})
            self.go(p)
            p.chats[key]["msgs"].insert(1, m("2", words))
            for _ in range(3):
                self.go(p)
            self.assertEqual((len(p.sent), self.rows(f"SELECT snippet FROM {table} WHERE conv=?", key)), (1, [(words,)]))

    # ------------------------------------------------ 人が話している会話
    def test_people_talk_keeps_the_robot_away(self):
        now, day = time.time(), 86400
        p = FakePage({"c1": th(m("1"), m("2", "担当です", mine=True))})
        self.go(p)
        self.assertAlmostEqual(self.conv("c1")["until"], now + 7 * day, delta=60)
        dm._save("c1", until=now + 7200)
        p.chats["c1"]["msgs"] += [m("3", "まだ続きます", mine=True, sec=day)]
        self.go(p)
        self.assertAlmostEqual(self.conv("c1")["until"], now + 6 * day, delta=60)       # いちばん新しい手の返事から 7 日
        p.chats["c1"]["msgs"] += [m("4", "前の分です", mine=True, sec=3 * day)]
        self.go(p)
        self.assertAlmostEqual(self.conv("c1")["until"], now + 6 * day, delta=60)       # 短くはしない
        dm._save("c1", until=now + 7200)
        p.chats["c1"]["msgs"] += [m("5", "時刻なし", mine=True, sec=None), m("6")]
        self.go(p)
        self.assertAlmostEqual(self.conv("c1")["until"], now + 7 * day, delta=60)
        self.assertEqual((p.sent, self.rows("SELECT msg_key FROM dm_items")), ([], [("6",)]))

    def test_person_and_guest_in_the_same_look(self):
        now = time.time()
        for i, last in enumerate((m("9", kind="other"), m("9", "まだですか"), m("9"))):
            for owner in ("auto", "human"):
                k = f"{owner}{i}"
                dm._save(k, owner=owner, until=now + 7200 if owner == "human" else None, last_key="1")
                p = FakePage({k: th(m("1"), m("2", "担当です", mine=True, sec=60), last)})
                self.go(p)
                got = self.conv(k)
                self.assertEqual((p.sent, got["owner"]), ([], "handoff" if (i, owner) == (1, "auto") else "human"), k)
                if got["owner"] == "human":
                    self.assertGreater(got["until"], now + 6 * 86400, k)
        for owner in ("stopped", "handoff"):
            dm._save(owner, owner=owner, last_key="1")
            self.go(FakePage({owner: th(m("1"), m("2", "担当です", mine=True, sec=60), m("9"))}))
            self.assertEqual(self.conv(owner)["owner"], owner)

    def test_expired_but_a_person_wrote_meanwhile(self):
        now = time.time()
        dm._save("c1", owner="human", until=now - 60, last_key="1")
        p = FakePage({"c1": th(m("1", sec=9 * 86400), m("2", "担当です", mine=True, sec=86400), m("3"))})
        self.go(p)
        self.assertEqual((p.sent, self.conv("c1")["owner"]), ([], "human"))
        self.assertGreater(self.conv("c1")["until"], now)

    # ------------------------------------------------ 一度見た文
    def test_what_was_left_to_people_stays_there(self):
        put({"dry_run": True})
        store.update_status(dm_look_done=False)
        p = FakePage({f"c{i}": th(m(f"k{i}", sec=None)) for i in range(5)})
        self.assertEqual(self.go(p)["items"], 5)
        put({"dry_run": False})
        self.go(p)
        self.assertEqual((p.sent, len(p.opened)), ([], 10))                             # 本番にしたら見直すが、たまった分へは返さない
        with store.db() as d:
            d.execute("UPDATE dm_convs SET sig='かわった'")
        self.go(p)
        self.assertEqual((p.sent, len(self.rows("SELECT * FROM dm_items"))), ([], 5))
        p.chats["c1"]["msgs"].append(m("new", sec=5))
        self.go(p)
        self.assertEqual([k for k, _ in p.sent], ["new"])

    def test_back_to_auto_does_not_answer_the_old_message(self):
        p = FakePage({"c1": th(m("1", "返金してください"))})
        self.go(p)
        dm._save("c1", owner="auto", until=time.time(), sig="")
        c = self.go(p)
        self.assertEqual((p.sent, c["handoff"], self.conv("c1")["owner"]), ([], 0, "auto"))

    def test_draft_is_answered_after_going_live(self):
        put({"dry_run": True})
        p = FakePage({"c1": th(m("1")), "c2": th(m("2", kind="other"))})
        self.go(p)
        put({"dry_run": False})
        self.go(p)
        self.assertEqual([k for k, _ in p.sent], ["dry", "1"])

    # ------------------------------------------------ 読めない会話
    def test_one_unreadable_chat_does_not_hide_the_rest(self):
        for err in (LayoutChanged("読めません"), RuntimeError("x")):
            k = type(err).__name__
            p = FakePage({k + "a": {"msgs": [m(k)], "err": err, "unread": True}, k + "b": th(m("2", "返金してください"))})
            c = self.go(p)
            self.assertEqual((c["handoff"], c["items"], c["open_fail"]), (1, 1, 1), k)
            self.assertEqual(self.rows("SELECT why FROM dm_items WHERE conv=?", k + "a"), [("開けなかった会話",)])
            n = len(p.opened)
            self.go(p)
            self.assertEqual(len(p.opened), n)                                         # 同じ会話を、くり返し開かない

    def test_only_unreadable_chats(self):
        p = FakePage({"a": {"msgs": [m("1")], "err": LayoutChanged("x")}})
        self.assertEqual([self.go(p)["items"] for _ in range(4)], [0, 0, 1, 0])         # 3 回目で、人に渡す
        self.assertEqual(len(p.opened), 3)

    def test_three_unreadable_in_a_row_is_a_new_layout(self):
        for err in (LayoutChanged("x"), RuntimeError("x")):
            p = FakePage({k: {"msgs": [m(k)], "err": err} for k in "abcd"})
            with self.assertRaises(type(err)):
                self.go(p)
            self.assertEqual((len(p.opened), self.rows("SELECT * FROM dm_items"), self.conv("a").get("sig")), (3, [], None))
        for err in (NotLoggedIn("x"), Blocked("x")):
            with self.assertRaises(type(err)):
                self.go(FakePage({"a": {"msgs": [m("1")], "err": err}}))

    # ------------------------------------------------ 10 件より下
    def test_reads_down_to_what_it_knows(self):
        store.update_status(dm_look_done=False)
        p = FakePage({f"c{i}": th(m(f"k{i}")) for i in range(14)})
        self.assertEqual((self.go(p)["items"], len(p.opened)), (14, 14))
        self.go(p)
        self.assertEqual(len(p.opened), 14)

    def test_more_than_it_can_see(self):
        store.update_status(dm_look_done=False)
        p = FakePage({f"c{i}": th(m(f"k{i}")) for i in range(45)})
        self.go(p)
        told = "SELECT COUNT(*) FROM events WHERE kind='handoff' AND level='warn' AND msg LIKE '%見きれていない%'"
        self.assertEqual((len(p.opened), self.rows(told)), (40, [(1,)]))
        for t in p.chats.values():
            t["msgs"].append(m(t["msgs"][0]["key"] + "x", mine=True))
        self.go(p)
        self.assertEqual(self.rows("SELECT SUM(n) FROM events WHERE msg LIKE '%見きれていない%'"), [(1,)])      # 1 日に 1 回まで
        store.update_status(dm_unseen_at=time.time() - 90000)
        with store.db() as d:
            d.execute("UPDATE dm_convs SET sig=''")
        self.go(p)
        self.assertEqual(self.rows("SELECT SUM(n) FROM events WHERE msg LIKE '%見きれていない%'"), [(2,)])

    def test_the_rest_goes_on_next_time(self):
        store.update_status(dm_look_done=False)
        p, clock = FakePage({f"c{i}": th(m(f"k{i}")) for i in range(30)}), Clock(1)
        real = p.open_chat

        def slow(key):
            clock.skew += 47
            return real(key)
        p.open_chat = slow
        with patch.object(dm, "time", clock):
            seen = [(self.go(p)["yielded"], len(p.opened)) for _ in range(3)]
        self.assertEqual(seen, [(True, 13), (True, 26), (False, 30)])                  # 上の 10 件がもう片づいていても、下の残りを忘れない
        self.assertEqual(len(self.rows("SELECT * FROM dm_items")), 30)

    # ------------------------------------------------ 同じ文がもう一度
    def test_same_words_right_after_the_reply(self):
        p = FakePage({"c1": th(m("1", "お願いします"))})
        p.sig = lambda t: dmpage.row_sig(next(x["text"] for x in reversed(t["msgs"]) if not x["mine"]))
        self.go(p)
        p.chats["c1"]["msgs"].append(m("2", "お願いします", sec=1))
        self.go(p)
        self.assertEqual((len(p.sent), self.rows("SELECT msg_key FROM dm_items")), (1, [("2",)]))
        n = len(p.opened)
        self.go(p)
        self.assertEqual(len(p.opened), n)

    def test_unread_mark_opens_once_an_hour(self):
        p = FakePage({"c1": th(m("1", kind="other"))})
        p.sig = lambda t: "いつも同じ"
        self.go(p)
        p.chats["c1"]["msgs"].append(m("2", kind="other"))
        p.chats["c1"]["unread"] = True
        for _ in range(3):
            self.go(p)
        self.assertEqual((len(p.opened), self.rows("SELECT msg_key FROM dm_items")), (2, [("1",), ("2",)]))
        store.update_status(dm_unread={k: v - 3700 for k, v in store.get("status")["dm_unread"].items()})
        self.go(p)
        self.assertEqual(len(p.opened), 3)

    # ------------------------------------------------ 文字でないもの・グループ・リクエスト
    def test_old_picture_number_in_the_ledger(self):
        dm._save("c1", last_key="o:dm-media", owner="auto")                            # 前の形の番号
        dm._save("c2", last_key="o:dm-media", owner="auto")
        p = FakePage({"c1": th(m("1"), m("o:1:1", kind="other"), m("3", "担当です", mine=True), m("4")), "c2": th(m("5"), m("o:5:1", kind="other"), m("6"))})
        self.go(p)
        self.assertEqual(([k for k, _ in p.sent], self.conv("c1")["owner"]), (["6"], "human"))

    def test_group_chat_is_left_to_people(self):
        p = FakePage({"g1234567890": th(m("1")), "g12-ab": th(m("2")), "g99": th(m("3"), m("4", "はい", mine=True))}, {"g555": th(m("5"))})
        self.go(p)
        self.assertEqual([k for k, _ in p.sent], ["2"])
        self.assertEqual(self.rows("SELECT conv, why FROM dm_items ORDER BY conv"), [("g1234567890", "グループの会話"), ("g555", "グループの会話")])

    def test_old_requests_are_not_answered(self):
        store.update_status(dm_look_done=False)
        p = FakePage((), {"r1": th(m("1", sec=None)), "r2": th(m("2", sec=None))})
        self.go(p)                                                                     # はじめは見るだけ
        p.reqs = {"new": th(m("3", sec=None)), **p.reqs, "deep": th(m("4", sec=None))}  # 上に来た物は新しい。下から出てきた物は、前からあった物
        self.go(p)
        self.go(p)
        self.assertEqual((len(p.accepted), [k for k, _ in p.sent]), (4, ["3"]))
        self.assertEqual(self.rows("SELECT conv FROM dm_items ORDER BY conv"), [("deep",), ("r1",), ("r2",)])
        self.go(p)
        self.assertEqual(store.get("status")["dm_req_seen"], {})                       # 一覧から消えた分は片づける

    def test_request_first_seen_long_ago(self):
        p = FakePage((), {"r1": th(m("1", sec=None))})
        store.update_status(dm_req_seen={dm.tag("r1"): time.time() - 90000})
        self.go(p)
        store.update_status(dm_req_seen=None)                                          # いつから見ているか分からない
        p.reqs = {"r2": th(m("2", sec=None))}
        self.go(p)
        self.assertEqual((p.sent, len(self.rows("SELECT * FROM dm_items"))), ([], 2))

    def test_reason_from_ai_is_not_logged(self):
        self.answer = {"action": "handoff", "text": "", "reason": NAME + "さんが口座の件で"}
        self.go(FakePage({"c1": th(m("1"))}))
        text = "\n".join(self.events())
        self.assertNotIn(NAME, text)
        self.assertNotIn("口座", text)
        self.assertIn("AI が、人が答えたほうがよいと判断しました", text)

    # ------------------------------------------------ 休み
    def tick(self, page):
        store.update_status(dm_next=0)
        self.go(page, dm.tick)
        return health.get("dm")

    def test_blocked_rests_longer_then_waits_for_a_person(self):
        p = FakePage(error=Blocked("X にアクセスを断られました（403）"))
        for hours in (6, 24):
            h = self.tick(p)
            self.assertEqual(h["state"], "rest")
            self.assertAlmostEqual(h["next_at"] - time.time(), hours * 3600, delta=60)
            self.assertFalse(health.allowed("dm"))
            with store.db() as d:
                d.execute("UPDATE health SET next_at=0 WHERE name='dm'")
        self.assertEqual(self.tick(p)["state"], "stopped")
        self.assertEqual(health.get("x")["state"], "ok")                               # 投稿は止めない
        n = p.tries
        state, _, why = self.go(p, dm.command)
        self.assertEqual((state, p.tries), ("failed", n))                              # 手動でも、休みの間は開かない
        self.assertIn("休んでいます", why)
        health.reopen("dm")
        ok = FakePage({"c1": th(m("1"))})
        self.assertEqual(self.go(ok, dm.command)[0], "ok")
        self.assertEqual((health.get("dm")["state"], store.get("status")["dm_blocks"]), ("ok", 0))

    def test_reasons(self):
        self.assertEqual(self.tick(FakePage(state="pin"))["state"], "stopped")
        self.assertIn("暗証番号", health.get("dm")["why"])
        health.ok("dm")
        self.assertEqual(self.tick(FakePage(error=LayoutChanged("作りが変わった")))["state"], "rest")
        self.assertEqual(health.get("x")["state"], "ok")
        health.ok("dm")
        self.tick(FakePage(error=NotLoggedIn("ログインしていません")))
        self.assertEqual((health.get("x")["state"], store.get("status")["logged_in"]), ("rest", False))
        health.ok("x")
        for state in ("ok", "ok", "rest"):
            self.assertEqual(self.tick(FakePage(error=RuntimeError("つながりません")))["state"], state)

    def test_empty_inbox_is_not_a_failure(self):
        self.assertEqual(self.go(FakePage(state="empty"), dm.command)[:2], ("empty", 0))
        put({"dm_enabled": False})
        p = FakePage({"c1": th(m("1"))})
        self.assertEqual((self.tick(p)["state"], p.opened), ("off", []))


class FullAuto(Run):
    """DM の全自動：人に回さずに片づける。"""
    locals().update({n: None for n in dir(Run) if n.startswith("test_")})
    LINK = "https://example.com/abc"

    def setUp(self):
        super().setUp()
        put({"dm_full_auto": True})
        with store.db() as d:
            d.execute("DELETE FROM rules")
            d.execute("INSERT INTO rules(name, kind, keywords, reply, priority, enabled, created) VALUES('全部','always','',?,1,1,0)", (f"ご案内\n{self.LINK}",))

    def write(self, *a, solo=False, **k):
        self.assertTrue(solo)
        return super().write(*a, **k)

    def left(self):
        return self.rows("SELECT (SELECT COUNT(*) FROM dm_items WHERE done=0), (SELECT COUNT(*) FROM handoffs WHERE done=0)")[0]

    def one(self, *msgs, **kw):
        p = FakePage({"c1": th(*msgs, **kw)})
        self.go(p)
        return [x[1] for x in p.sent]

    def test_answers_without_a_person(self):
        out = self.one(m("1"))
        self.assertTrue(out[0].startswith("50円からです") and out[0].endswith(dm.AUTO_NOTE))
        self.assertEqual(self.left(), (0, 0))

    def test_follow_up_right_after_an_answer(self):
        p = FakePage({"c1": th(m("1"))})
        self.go(p)
        new = self.rows("SELECT key FROM dm_sent")[0][0]
        p.chats["c1"] = th(m("1"), m(new, "50円からです", mine=True, sec=60), m("2", "ぷにぷには？", sec=10))
        self.go(p)
        self.assertEqual((len(p.sent), self.left()), (2, (0, 0)))
        self.assertNotIn(dm.AUTO_NOTE, p.sent[1][1])

    def test_trouble_goes_to_a_ticket_once(self):
        a = m("1", "お金払ったのに届かないです")
        out = self.one(a)
        self.assertTrue(self.LINK in out[0] and "チケット" in out[0] and not self.asked)
        self.assertEqual(self.left(), (0, 0))
        new = self.rows("SELECT key FROM dm_sent")[0][0]
        self.assertEqual(self.one(a, m(new, out[0], mine=True, sec=60), m("2", "返金してください", sec=5)), [])      # くり返さず、ここで初めて人へ
        self.assertEqual(self.left(), (0, 1))

    def test_ai_says_a_person_is_needed(self):
        self.answer = {"action": "handoff", "text": "", "reason": ""}
        self.assertIn("チケット", self.one(m("1"))[0])

    def test_ai_is_down(self):
        self.answer = ai.AIError("だめ")
        out = self.one(m("1"))
        self.assertTrue(self.LINK in out[0] and "50円" not in out[0])
        self.assertEqual(self.left(), (0, 0))

    def test_asks_for_a_discount(self):
        self.answer = ai.AIError("もとに無い言葉（値下げ）が入っていました")
        out = self.one(m("1", "あと1円足りない😭"), m("2", "値下げとかできませんか？"))
        self.assertTrue("お約束できません" in out[0] and self.LINK in out[0])
        self.answer = {"action": "handoff", "text": "", "reason": ""}
        self.assertIn("お約束できません", self.one(m("3", "割引ありますか"))[0])
        self.assertEqual(self.left(), (0, 0))

    def test_ads_get_nothing(self):
        self.answer = {"action": "skip", "text": "", "reason": "宣伝"}
        self.assertEqual((self.one(m("1")), self.left()), ([], (0, 0)))

    def test_pictures_and_emoji(self):
        self.assertIn("画像", self.one({**m("o:1", kind="other"), "media": True})[0])
        self.assertEqual(self.one({**m("o:2", kind="other"), "emoji": True}), [])
        self.assertEqual(self.left(), (0, 0))
        self.assertEqual(self.one(m("o:3", kind="other")), [])                                # 何か分からない物だけは残す
        self.assertEqual(self.left(), (1, 0))

    def test_stop(self):
        self.assertEqual((self.one(m("1", "停止")), self.conv("c1")["owner"]), ([], "stopped"))
        self.assertEqual(self.one(m("1", "停止"), m("2", "やっぱり教えて")), [])
        self.assertEqual(self.left(), (0, 0))

    def test_old_ones(self):
        self.assertTrue(self.one(m("1", sec=3 * 86400))[0].startswith(dm.AUTO_LATE))
        self.assertEqual(self.one(m("2", sec=8 * 86400)), [])
        self.assertEqual(self.left(), (0, 0))

    def test_waits_while_a_person_is_talking(self):
        self.assertEqual(self.one(m("1"), m("2", "手で返事", mine=True, sec=3600), m("3", sec=60)), [])
        self.assertEqual((self.conv("c1").get("sig"), self.left()), ("", (0, 0)))
        self.assertEqual(len(self.one(m("1"), m("2", "手で返事", mine=True, sec=7 * 3600), m("3", sec=60))), 1)

    def test_same_person_has_a_limit(self):
        with store.db() as d:
            for i in range(dm.AUTO_CONV_MAX):
                d.execute("INSERT INTO replied(conv, msg_hash, at, dry) VALUES('c1',?,?,0)", (f"k{i}", time.time() - 7200))
        self.assertEqual((self.one(m("1")), self.left()), ([], (1, 0)))

    def test_hourly_limit_waits_for_the_next_time(self):
        put({"max_replies_hour": 1})
        p = FakePage({k: th(m(k + "1")) for k in ("a", "b")})
        self.go(p)
        self.assertEqual((len(p.sent), self.left()), (1, (0, 0)))
        put({"max_replies_hour": 5})
        self.go(p)
        self.assertEqual([x[0] if isinstance(x, tuple) else x for x in p.opened].count("b"), 2)
        self.assertEqual(len(p.sent), 2)

    def test_what_was_left_before_is_finished(self):
        """全自動にする前に未対応へ残した会話は、見た印が付いていても片づける。"""
        put({"dm_full_auto": False})
        p = FakePage({"c1": th(m("1", sec=2 * 86400))})
        self.go(p)
        self.assertEqual((p.sent, self.left()), ([], (1, 0)))
        put({"dm_full_auto": True})
        self.go(p)
        self.assertEqual((len(p.sent), self.left()), (1, (0, 0)))
        self.go(p)
        self.assertEqual(len(p.sent), 1)

    def test_turned_off_just_before_sending(self):
        def write(*a, **k):
            put({"dm_full_auto": False})
            return self.answer, 0.1
        with patch.object(ai, "write_reply", write):
            self.assertEqual(self.one(m("1")), [])

    def test_fixed_texts_promise_nothing(self):
        for k in dm.AUTO_TEXT:
            t = dm.auto_text(k, dm.rules())
            self.assertEqual((ai.made_up(t, "Discord 返金"), ai.check_text(t, self.LINK, ai.REPLY_MAX, False)), ("", ""), k)


# ---------------------------------------------------------------- 画面（WebKit）
CHATS = NAV + '''<div id="list">@@ROWS</div><div id="chat"></div><script>
const chats=@@CHATS;window.sent=[];const mode="@@MODE";
function draw(k){const c=chats[k];document.getElementById('chat').innerHTML='<div data-testid="dm-conversation-header"><a href="/taro1">t</a></div><div data-testid="dm-conversation-username">たろう</div><div data-testid="dm-message-list" style="width:380px">'+
 c.map(m=>'<div style="display:flex;justify-content:'+(m[1]?'flex-end':'flex-start')+'"><div>'+(m[2]===null?'<img data-testid="dm-media" width="120" height="80" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">':'<div data-testid="message-text-'+m[0]+'" style="max-width:200px">'+m[2]+'</div>')+'<time datetime="2026-12-25T00:00:00Z">1</time></div></div>').join('')+
 '</div><textarea data-testid="dm-composer-textarea" onkeydown="if(event.key===\\'Enter\\'&&!event.shiftKey){event.preventDefault();send(\\''+k+'\\')}"></textarea><button data-testid="dm-composer-send-button" onclick="send(\\''+k+'\\')">Send</button>';
 document.querySelector('textarea').value=window.left||'';}
function send(k){const t=document.querySelector('textarea');window.sent.push(t.value);if(mode==='stuck')return;const v=t.value.replace(/\\n/g,'<br>');chats[k].push(['new1',1,v]);window.left='';draw(k);}
</script>'''


# 12/25 に本物の画面で確かめた会話の作り：[番号, 自分か, 文（None＝画像・":絵"＝絵文字だけ・";文"＝番号の無い文字）, その前の日付の行, 時刻]
REAL_DRAW = """const WHEN="2026-12-25T00:00:00Z",w=new Date(WHEN),hm=String(w.getHours()).padStart(2,'0')+':'+String(w.getMinutes()).padStart(2,'0');
const DAY=w.toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric'})+' at '+hm;
function line(m,i){const col=m[1]?'sent':'received',day=m[3]===undefined?(i?'':DAY):m[3];let body;
 if(m[2]===null)body='<img width="184" height="200" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">';else if((m[2]||'')[0]===';')body='<div id="c-'+m[0]+'-content"><span>'+m[2].slice(1)+'</span></div>';else if(m[2]===':絵')body='<img width="24" height="24" alt="👍" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">';
 else body=(m[5]?'<div data-testid="message-text-old">'+m[5]+'</div>':'')+'<div data-testid="message-text-'+m[0]+'"><span data-message-text=""><span dir="auto"><span>'+m[2].replace(/https?:\\/\\/(\\S+)/g,'<a>$1</a>')+'</span></span></span></div>';
 return (day?'<div data-dm-item-key="dateBoundary-'+m[0]+'" style="height:40px">'+day+'</div>':'')+'<div data-dm-item-key="'+m[0]+'"><div data-dm-message-row="'+m[0]+'" data-testid="message-'+m[0]+'" data-send-status="'+(m[6]||'sent')+'">'
  +'<span id="r'+i+'-sender" hidden>'+(m[1]?'You':'たろう')+'</span><span id="r'+i+'-time" hidden>'+(m[4]||hm)+'</span><div data-message-content data-message-content-column="'+col+'" style="width:200px">'+body+'</div></div></div>';}
function draw(k){const c=chats[k],full=!window.long;document.getElementById('chat').innerHTML='<div data-testid="dm-conversation-header"><a href="https://x.com/taro1">t</a><div data-testid="dm-conversation-username">たろう</div></div><div data-testid="dm-message-scroller" style="height:500px;overflow:auto"><div data-testid="dm-message-list">'
 +(full?'<div data-dm-item-key="ConversationHeader"><div data-testid="dm-conversation-header-item" style="height:40px">たろう</div></div>':'')+c.map(line).join('')+'<div data-dm-item-key="n1-messageId" style="height:20px">お知らせの行</div></div></div>'
 +'<textarea data-testid="dm-composer-textarea" onkeydown="if(event.key===\\'Enter\\'&&!event.shiftKey){event.preventDefault();send(\\''+k+'\\')}"></textarea><button data-testid="dm-composer-send-button" onclick="send(\\''+k+'\\')">Send</button>';
 document.querySelector('textarea').value=window.left||'';}
"""


def shadow(page):
    """本物のチャットと同じく、画面を影の部品（shadow DOM）の中に作る。中の物は document.querySelector では見つからない。"""
    if not isinstance(page, str):
        return page
    html, tag, script = page.partition("<script>")
    script = script.replace("document.getElementById", "R.getElementById").replace("document.querySelector", "R.querySelector")
    return ('<div id="x-chat"><template shadowrootmode="open"><style>p{color:#000}</style>' + html + "</template></div><script>const R=document.getElementById('x-chat').shadowRoot;</script>"
            + tag + script)


def inbox(chats, mode="ok", real=False):
    import json
    page = CHATS
    if real:
        a, z = page.index("function draw(k)"), page.index("function send(k)")
        page = page[:a] + REAL_DRAW + page[z:]
    rows = "".join(f'<div data-testid="dm-conversation-item-{k}" onclick="draw(\'{k}\')">たろう {i + 1}分 {c[-1][2]}</div>' for i, (k, c) in enumerate(chats.items()))
    return page.replace("@@ROWS", rows).replace("@@CHATS", json.dumps(chats)).replace("@@MODE", mode)


class Chat(Screen):
    locals().update({n: None for n in dir(Screen) if n.startswith("test_")})      # 土台の試験は、もとのファイルで流す
    INBOX = B.CHAT.split("?")[0]
    wrap = staticmethod(shadow)

    def setUp(self):
        super().setUp()
        for p in (patch.object(dmpage, "time", self.clock), patch.object(dmpage, "human_pause", lambda *a: None)):
            p.start()
            self.patches.append(p)

    def browser(self):
        b = dmpage.DMPage()
        b.ctx, b.page = self.ctx, self.ctx.new_page()
        b.page.on("response", b._on_response)
        return b

    def inbox(self, page, requests=False):
        self.pages[self.INBOX + ("/requests" if requests else "")] = self.wrap(page)
        return self.b.open_inbox(requests=requests)

    def test_inbox_says_what_it_sees(self):
        self.assertEqual(self.inbox(inbox({"a": [["1", 0, "はい"]]})), "ok")
        self.assertEqual(self.inbox(NAV + '<div data-testid="dm-inbox">まだメッセージはありません</div>'), "empty")
        self.assertEqual(self.inbox(NAV + '<div data-testid="pin-code-input-container"><input></div>'), "pin")
        with self.assertRaises(LayoutChanged):                                         # 読めないのに「0 件」と言わない
            self.inbox(NAV + '<div data-testid="dm-something">?</div>')
        with self.assertRaises(NotLoggedIn):
            self.cookie(False)
            self.inbox('<a href="/i/flow/login">Log in</a>')
        with self.assertRaises(Blocked):
            self.inbox((403, "no"))

    def test_reads_both_sides_and_pictures(self):
        self.inbox(inbox({"a": [["1", 0, "ねだん"], ["2", 1, "はい"], ["3", 0, None]], "b": [["7", 0, "x"]]}))
        self.assertEqual([r["key"] for r in self.b.rows(10)], ["a", "b"])
        t = self.b.open_chat("a")
        self.assertEqual([(x["kind"], x["mine"], x["text"]) for x in t["msgs"]], [("text", False, "ねだん"), ("text", True, "はい"), ("other", False, "")])
        self.assertEqual((t["who"], t["start"], t["first_mine"], bool(t["msgs"][0]["at"])), ("たろう（@taro1）", True, False, True))

    def test_pictures_have_their_own_numbers(self):
        keys = {}
        for name, chat in {"a": [["1", 0, "x"], ["", 0, None], ["", 1, None], ["2", 0, "y"], ["", 0, None]], "b": [["", 0, None], ["", 0, None], ["5", 0, "z"]],
                           "c": [["", 0, None], ["", 1, None]]}.items():
            self.inbox(inbox({name: chat}))
            keys[name] = [x["key"] for x in self.b.open_chat(name)["msgs"]]
        self.assertEqual(keys["a"], ["1", "o:1:1", "o:1:2", "2", "o:2:1"])
        self.assertEqual(keys["b"], ["o:5:-2", "o:5:-1", "5"])
        self.assertEqual(keys["c"], ["o:dm-media:1", "o:dm-media:2"])

    def test_long_list_that_drops_what_is_off_the_screen(self):
        page = NAV + """<div id="s" style="height:600px;overflow:auto"><div id="in" style="position:relative;height:3500px"></div></div><div id="chat"></div><script>
const s=document.getElementById('s'),box=document.getElementById('in');
function render(){const a=Math.max(0,Math.floor(s.scrollTop/70)-1),z=Math.min(50,a+11);let h='';
 for(let i=z-1;i>=a;i--)h+='<div data-testid="dm-conversation-item-k'+i+'" style="position:absolute;height:70px;top:'+i*70+'px" onclick="go('+i+')">相手'+i+(i===3?'<i data-testid="unread-dot"></i>':'')+'</div>';box.innerHTML=h;}
function go(i){document.getElementById('chat').innerHTML='<div data-testid="dm-message-list"><div data-testid="message-text-m'+i+'">文'+i+'</div></div><textarea data-testid="dm-composer-textarea"></textarea>';}
s.onscroll=render;render();</script>"""
        self.clock.rate = 8                                                            # 画面が描き直すのを待てる速さ
        self.inbox(page)
        self.assertEqual([r["key"] for r in self.b.rows(5)], [f"k{i}" for i in range(5)])
        self.assertEqual([r["key"] for r in self.b.rows(10, 40, lambda r: False)], [f"k{i}" for i in range(40)])
        self.assertEqual([r["key"] for r in self.b.rows(60)], [f"k{i}" for i in range(50)])      # 終わりまで
        got = self.b.rows(10, 40, lambda r: int(r["key"][1:]) >= 20)
        self.assertTrue(21 <= len(got) < 40)
        self.assertEqual([r["key"] for r in got if r["unread"]], ["k3"])
        self.assertEqual(self.b.open_chat("k0")["msgs"][0]["key"], "m0")          # 下まで読んだあとでも、一番上の会話を開ける
        self.assertEqual(self.b.open_chat("k37")["msgs"][0]["key"], "m37")

    def test_send(self):
        self.inbox(inbox({"a": [["1", 0, "ねだん"]]}))
        self.b.page.evaluate("window.left='前の文'")
        self.b.open_chat("a")
        self.assertIsNone(self.b.send("1行目\n2行目", "1", dry=True))
        self.assertEqual((self.sent(), self.b.page.input_value("textarea")), ([], ""))
        with self.assertRaises(dmpage.Changed):
            self.b.send("返事", "0")
        with self.assertRaises(Canceled):
            self.b.send("返事", "1", before_send=lambda: False)
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.b.send("1行目\n2行目", "1", before_send=lambda: True), "new1")
        self.assertEqual(self.sent(), ["1行目\n2行目"])

    def test_send_that_does_not_appear_is_unsure(self):
        self.inbox(inbox({"a": [["1", 0, "ねだん"]]}, mode="stuck"))
        self.b.open_chat("a")
        with self.assertRaises(Unsure):
            self.b.send("返事", "1", before_send=lambda: True)

    def test_the_real_passcode_screen(self):
        """12/25 の本物の形：左のメニューは無く、影の中に、1 つの入力欄で 4 桁ぶん。"""
        page = """<div><div data-testid="pin-title">Enter Passcode</div><div>Your passcode is required to recover your encryption keys</div>
<div role="group" aria-label="Passcode" data-testid="pin-code-input-container"><input inputmode="numeric" pattern="[0-9]*" autocomplete="off" aria-label="Digit 1 of 4" type="text"></div>
<button data-testid="pin-forgot-pin" type="button">Forgot passcode</button></div>"""
        self.assertEqual(self.inbox(page), "pin")
        self.assertTrue(dmpage.chat_pin_visible(self.b.page))
        self.assertEqual(self.inbox("<div><p>Welcome to your inbox!</p></div>"), "empty")

    def test_messages_without_a_list_around_them(self):
        self.inbox(inbox({"a": [["1", 0, "ねだん"], ["2", 1, "はい"]]}).replace('data-testid="dm-message-list" style="width:380px"', 'style="width:380px"'))
        self.assertEqual([(x["key"], x["mine"]) for x in self.b.open_chat("a")["msgs"]], [("1", False), ("2", True)])

    def test_sig_ignores_the_clock(self):
        a, b, c = (dmpage.row_sig(t) for t in ("たろう 3分 ねだんは？", "たろう 昨日 ねだんは？", "たろう 3分 べつの話"))
        self.assertEqual((a == b, a == c), (True, False))


class RealChat(Chat):
    """12/25 に本物で確かめた作りの会話（行ごとの印・日付の行・画面の外は消える）。"""
    locals().update({n: None for n in dir(Chat) if n.startswith("test_")})

    def read(self, chat, **kw):
        self.inbox(inbox({"a": chat}, real=True, **kw))
        return self.b.open_chat("a")

    def test_rows(self):
        now = datetime.datetime.fromtimestamp(self.clock.time())
        self.clock.skew += now.replace(hour=12, minute=0).timestamp() - self.clock.time()
        t = self.read([["u1", 0, "ねだん", "Yesterday 23:58", "23:58"], ["u2", 1, "はい", "", "00:03"], ["u3", 0, None, "Today 11:50", "11:50"], ["u4", 1, ":絵", "", "11:51"],
                       ["u5", 0, "引用への返事", "", "11:52", "前の自分の文"]])
        self.assertEqual([(m["key"], m["kind"], m["mine"], m["text"]) for m in t["msgs"]],
                         [("u1", "text", False, "ねだん"), ("u2", "text", True, "はい"), ("o:u3", "other", False, ""), ("o:u4", "other", True, ""), ("u5", "text", False, "引用への返事")])
        day, prev = now.date().isoformat(), (now.date() - datetime.timedelta(days=1)).isoformat()
        self.assertEqual([m["at"][:16] for m in t["msgs"]], [prev + "T23:58", day + "T00:03", day + "T11:50", day + "T11:51", day + "T11:52"])
        self.assertEqual((t["who"], t["start"], t["first_mine"]), ("たろう（@taro1）", True, False))

    def test_emoji_inside_a_message(self):
        t = self.read([["u1", 0, 'ありがとう<img width="18" height="18" alt="🙏" src="data:,">です']])
        self.assertEqual(t["msgs"][0]["text"], "ありがとう🙏です")

    def test_emoji_alone_without_an_image(self):
        t = self.read([["u1", 0, ";👋"], ["u2", 0, ";👍🏻 ❤️"], ["u3", 0, ";消された文 1"], ["u4", 0, None]])
        self.assertEqual([(m["kind"], bool(m["emoji"]), bool(m["media"])) for m in t["msgs"]], [("other", True, False), ("other", True, False), ("other", False, False), ("other", False, True)])

    def test_older_messages_are_read_when_only_theirs_are_on_the_screen(self):
        """画面には相手の文だけ。上へ送ると、前の自分の文が出てくる（下の行は消える）。"""
        self.clock.rate = 5                                                            # 画面が描き直すのを待てる速さ
        self.inbox(inbox({"a": [["u3", 0, "3", "", "10:03"], ["u4", 0, "4", "", "10:04"]]}, real=True))
        self.b.page.evaluate("""() => { window.long = true; const old = draw; draw = k => { old(k); const s = R.querySelector('[data-testid=dm-message-scroller]'), top = chats[k], low = s.innerHTML;
            s.style.height = '30px'; let up = false; s.onscroll = () => { if (s.scrollTop === 0 && !up) { up = true; chats[k] = [['u1', 1, '1', 'Sunday 10:01', '10:01'], ['u2', 0, '2', '', '10:02'], ...top.slice(0, 1)]; old(k); } }; s.scrollTop = 20; }; }""")
        t = self.b.open_chat("a")
        self.assertEqual([(m["key"], m["mine"]) for m in t["msgs"]], [("u1", True), ("u2", False), ("u3", False), ("u4", False)])
        self.assertTrue(all(m["at"] for m in t["msgs"]))
        self.assertFalse(t["start"])

    def test_not_the_start_when_the_header_is_off_the_screen(self):
        self.inbox(inbox({"a": [["u1", 1, "1"], ["u2", 0, "2"]]}, real=True))
        self.b.page.evaluate("window.long = true")
        self.assertFalse(self.b.open_chat("a")["start"])

    def test_send(self):
        self.read([["u1", 0, "ねだん"]])
        self.assertEqual(self.b.send("1行目\n2行目", "u1", before_send=lambda: True), "new1")
        self.assertEqual(self.sent(), ["1行目\n2行目"])

    def test_a_link_is_shown_without_its_head(self):
        self.read([["u1", 0, "入れません"]])
        self.assertEqual(self.b.send("こちらです\nhttps://example.com/abc\n\n※自動返信です", "u1", before_send=lambda: True), "new1")
        self.assertIn("example.com/abc", self.b._read()["msgs"][-1]["text"])
        self.assertNotIn("https", self.b._read()["msgs"][-1]["text"])
        same = dmpage._shown
        self.assertTrue(same("あ https://example.com/very/long い", "あ example.com/ve…い") and same("あ", " あ\n"))
        self.assertFalse(same("あ https://a.jp/1 い", "あ い") or same("あ https://a.jp/1", "べつの文 a.jp/1") or same("あ", "あい"))

    def test_still_sending_is_not_sent(self):
        self.inbox(inbox({"a": [["u1", 0, "ねだん"]]}, real=True).replace("['new1',1,v]", "['new1',1,v,'',hm,'','sending']"))
        self.b.open_chat("a")
        with self.assertRaises(Unsure):
            self.b.send("返事", "u1", before_send=lambda: True)

    def test_days(self):
        now = datetime.datetime(2026, 12, 25, 12, 0)                                                 # 金曜
        for text, want in {"Today 9:05": "2026-12-25", "11:50": "2026-12-25", "Yesterday 10:43": "2026-12-24", "Sunday 12:27": "2026-12-20", "Friday 12:27": "2026-12-18",
                           "Sun, Nov 22 at 15:08": "2026-11-22", "Wed, Dec 31 at 23:00": "2025-12-31", "Mon, Dec 22, 2025 at 3:08 PM": "2025-12-22",
                           "昨日 10:43": "2026-12-24", "日曜日 12:27": "2026-12-20", "11月22日(日) 15:08": "2026-11-22", "2025年11月22日 15:08": "2025-11-22", "今日 午後3:08": "2026-12-25"}.items():
            self.assertEqual(str(dmpage._day(text, now)), want, text)
        for text in ("", "Yesterday", "なにか 10:43", "Feb 31 at 10:00"):
            self.assertIsNone(dmpage._day(text, now), text)
        self.assertEqual([dmpage._clock(t) for t in ("3:08 PM", "12:05 am", "午後3:08", "午前12:05", "23:59", "x")], [(15, 8), (0, 5), (15, 8), (0, 5), (23, 59), None])


class PlainChat(Chat):
    """影の中でない、ふつうの作りでも同じに動く。"""
    wrap = staticmethod(lambda page: page)


# ---------------------------------------------------------------- ログインの窓口
class FakeCtx:
    def __init__(self, cookies):
        self.jar = list(cookies)

    def cookies(self, *a):
        return list(self.jar)

    def clear_cookies(self):
        self.jar = []

    def add_cookies(self, c):
        self.jar += c


class FakeLogin:
    def __init__(self, *answers, inbox=("empty",), pin_ok=True):
        self.answers, self.inboxes, self.pin_ok, self.typed = list(answers), list(inbox), pin_ok, []
        self.ctx, self.page = FakeCtx([{"name": "auth_token", "value": "old"}]), self
        self.keyboard = self

    __call__, __enter__, __exit__ = FakePage.__call__, FakePage.__enter__, FakePage.__exit__

    def screenshot(self, **k):
        return b"x"

    def require_login(self):
        a = self.answers.pop(0)
        if a:
            raise a

    def open_inbox(self, requests=False, wait=25):
        a = self.inboxes.pop(0)
        if isinstance(a, Exception):
            raise a
        self.pin_shown = a == "pin"
        return a

    def query_selector_all(self, sel):
        return []

    def query_selector(self, sel):
        return self if self.pin_shown else None

    def is_visible(self):
        return True

    def type(self, text, delay=0):
        self.typed.append(text)
        self.pin_shown = not self.pin_ok


class Login(Data):
    NEW = [{"name": "auth_token", "value": "new"}]

    def setUp(self):
        super().setUp()
        control.stop.clear()
        p = patch.object(xlogin, "time", Clock(200))
        p.start()
        self.patches.append(p)

    def job(self, job, value, fake):
        with patch.object(B, "Browser", fake), patch.object(dmpage, "DMPage", fake):
            job.start(value)
            self.assertTrue(control.login_wanted.is_set() or not job.running())
            for _ in range(400):
                if not job.running() and not control.login_wanted.is_set():
                    break
                time.sleep(0.01)
            for t in threading.enumerate():
                if "(_go)" in t.name:
                    t.join(5)           # 終わりの印（台帳）まで書き終えてから、フォルダを片付ける
        self.assertFalse(control.login_wanted.is_set())                                # かならず、ほかの仕事に返す
        return job.status()

    def test_import(self):
        health.stop("x", "ログインしていません")
        f = FakeLogin(None, None)
        st = self.job(xlogin.Importer(), self.NEW, f)
        self.assertEqual((st["state"], f.ctx.jar, health.get("x")["state"]), ("done", self.NEW, "ok"))

    def test_other_account_forgets_the_name(self):
        for old, new, name in (("u%3D1", "u%3D1", "me1"), ("u%3D1", "u%3D2", ""), ("u%3D1", None, "me1")):
            store.put("my_handle", "me1")
            f = FakeLogin(None, None)
            f.ctx.jar.append({"name": "twid", "value": old})
            self.job(xlogin.Importer(), self.NEW + ([{"name": "twid", "value": new}] if new else []), f)
            self.assertEqual(store.get("my_handle"), name)

    def test_failed_import_keeps_the_old_login(self):
        cases = ((NotLoggedIn("x"), "この値では"), (Blocked("断られました（403）"), "値のせいとは限りません"), (LayoutChanged("作りが変わった"), "値のせいとは限りません"),
                 (AccountLocked("ロックされています"), "ロック"), (ValueError("secret-value"), "ValueError"))
        for err, words in cases:
            f = FakeLogin(err)
            st = self.job(xlogin.Importer(), self.NEW, f)
            self.assertEqual((st["state"], f.ctx.jar[0]["value"]), ("failed", "old"), words)
            self.assertIn(words, st["label"])
            self.assertNotIn("secret-value", st["label"])
        f = FakeLogin(None, NotLoggedIn("x"))
        self.assertIn("すぐに X 側で", self.job(xlogin.Importer(), self.NEW, f)["label"])
        self.assertEqual(f.ctx.jar[0]["value"], "old")

    def test_pin(self):
        health.stop("dm", dm.PIN_WHY)
        f = FakeLogin(inbox=("pin", "empty"))
        self.assertEqual((self.job(xlogin.PinJob(), "1234", f)["state"], f.typed, health.get("dm")["state"]), ("done", ["1234"], "rest"))
        self.assertTrue(health.allowed("dm"))
        self.assertEqual(self.job(xlogin.PinJob(), "1234", FakeLogin(inbox=("ok",)))["state"], "done")

    def test_pin_that_fails(self):
        for f, words, typed in ((FakeLogin(inbox=("pin",), pin_ok=False), "通りませんでした", 1), (FakeLogin(inbox=("pin", "pin")), "また聞かれました", 1),
                                (FakeLogin(inbox=(Blocked("断られました（403）"),)), "断られました", 0), (FakeLogin(inbox=(NotLoggedIn("ログインしていません"),)), "ログインしていません", 0)):
            st = self.job(xlogin.PinJob(), "1234", f)
            self.assertEqual((st["state"], len(f.typed)), ("failed", typed), words)
            self.assertIn(words, st["label"])
        f = FakeLogin()
        self.assertEqual((self.job(xlogin.PinJob(), "12a4", f)["state"], f.typed), ("failed", []))
        self.assertNotIn("1234", "\n".join(self.events()))

    def test_waits_for_the_running_job(self):
        B.PROFILE_LOCK.acquire()
        t = threading.Timer(0.3, B.PROFILE_LOCK.release)
        t.start()
        self.assertEqual(self.job(xlogin.PinJob(), "1234", FakeLogin(inbox=("ok",)))["state"], "done")
        t.join()

    def test_window(self):
        with patch.multiple(xlogin, PORT=0, TOKEN_FILE=os.path.join(self.tmp.name, "t")):
            srv = xlogin.serve()
            try:
                with patch.object(xlogin, "PORT", srv.server_address[1]):
                    self.assertIn("state", xlogin.call("pin_status"))
                    with self.assertRaises(Exception):
                        xlogin.call("start")
                    with patch.object(xlogin, "token", side_effect=["bad", "good"]), self.assertRaises(Exception):
                        xlogin.call("pin_status")
                self.assertEqual(os.stat(xlogin.TOKEN_FILE).st_mode & 0o777, 0o600)
            finally:
                srv.shutdown()
                srv.server_close()


del Screen      # 取りこんだ土台の試験を、ここでもう一度流さない
if __name__ == "__main__":
    unittest.main()
