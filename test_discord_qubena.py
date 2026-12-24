"""🎓 Qubena 統合（discord_free/qubena.py）の単体テスト。

- progress bar: autoqb-bot/watch.js::progressBar の round-8 fix と同じ契約を Python で満たすか
- _safe_slice: astral emoji を UTF-16 code unit で切らないか（Discord 400 50035 対策）
- get/set_default_profile: round-trip、無効入力拒否、guild スコープ優先、ファイル mode 0600
- 購読の永続化: add/remove_by_job/一覧、無効エントリ拒否、ファイル mode 0600
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# qubena モジュールは import 時に env を読むので、テスト前にクリーン化する
os.environ.pop("QUBENA_ALLOWED_USER_IDS", None)
os.environ.pop("DISCORD_OWNER_IDS", None)

from discord_free import qubena as Q  # noqa: E402


class ProgressBarTest(unittest.TestCase):
    """autoqb-bot/watch.js の round-8 review fix を Python 側でも守る。"""

    def _cells(self, bar: str):
        inside = bar.split("[", 1)[1].split("]", 1)[0]
        return (inside.count("█"), inside.count("▓"), inside.count("·"), len(inside))

    def test_zero_done_returns_empty_not_zero_slash_N(self):
        self.assertEqual(Q._bar_cells(0, 0, 0, 5), "")
        self.assertEqual(Q._bar_cells(0, 0, 0, None), "")

    def test_err_visible_when_ok_reaches_total(self):
        # round-8 C2: ok が total に達しても err が消えない
        bar = Q._bar_cells(5, 2, 7, 5)
        ok, err, rem, total = self._cells(bar)
        self.assertEqual(total, 20)
        self.assertGreaterEqual(err, 1, f"err cells vanished: {bar}")
        self.assertGreaterEqual(ok, 1)

    def test_overrun_promotes_total_with_bang(self):
        # round-8 C3: declared max 超過時、総数を昇格し "!" を付ける
        bar = Q._bar_cells(5, 2, 7, 5)
        self.assertIn("7/7!", bar)

    def test_stepsdone_leads_outcome_counters(self):
        # round-8 C4: stepsDone=3, ok/err=0 でも 3/3 と表示
        bar = Q._bar_cells(0, 0, 3, None)
        self.assertIn("3/3", bar)
        ok, err, rem, total = self._cells(bar)
        self.assertEqual(total, 20)
        self.assertEqual(rem, 20)  # 色塗りの手がかりなし → 全部 rem

    def test_invariant_cells_sum_to_20(self):
        samples = [
            (10, 0, 10, 10), (0, 10, 10, 10), (5, 5, 10, 10),
            (1, 19, 20, 20), (19, 1, 20, 20),
            (100, 1, 101, 100), (1, 0, 1, 1000), (0, 1, 1, 1000), (1, 1, 2, 2),
        ]
        for ok, err, done, mx in samples:
            bar = Q._bar_cells(ok, err, done, mx)
            if not bar:
                continue
            o, e, r, t = self._cells(bar)
            self.assertEqual(t, 20, f"width != 20: {bar}")
            self.assertEqual(o + e + r, 20, f"cells don't sum: {bar}")

    def test_tiny_err_still_shows_one_cell(self):
        bar = Q._bar_cells(100, 1, 101, 1000)
        _, err, _, _ = self._cells(bar)
        self.assertGreaterEqual(err, 1)


class SafeSliceTest(unittest.TestCase):
    def test_short_passthrough(self):
        self.assertEqual(Q._safe_slice("hello", 100), "hello")
        self.assertEqual(Q._safe_slice("", 100), "")

    def test_astral_kept_as_single_codepoint(self):
        # Python 3 の str は code-point 列。astral emoji は len==1 でカウントされ、
        # JS の surrogate split 問題は発生しない。400 code-point 上限で切る。
        s = "x" * 399 + "🙂" + "tail"
        out = Q._safe_slice(s, 400)
        self.assertEqual(len(out), 400)
        # 400 番目は "🙂" （インデックス 399）。
        self.assertEqual(out[-1], "🙂")

    def test_cap_at_max_units(self):
        s = "x" * 500
        self.assertEqual(len(Q._safe_slice(s, 400)), 400)

    def test_non_string_passthrough(self):
        self.assertEqual(Q._safe_slice(None, 10), None)


class DefaultsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
        self._tmp.close()
        os.unlink(self._tmp.name)
        self._patch = patch.object(Q, "_DEFAULTS_FILE", Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        try:
            os.unlink(self._tmp.name)
        except FileNotFoundError:
            pass

    def test_round_trip(self):
        Q.set_default_profile(10001, "default", 20001)
        self.assertEqual(Q.get_default_profile(10001, 20001), "default")

    def test_guild_scope_preferred_over_user_only(self):
        Q.set_default_profile(10001, "u_default", None)
        Q.set_default_profile(10001, "g_default", 20001)
        self.assertEqual(Q.get_default_profile(10001, 20001), "g_default")
        self.assertEqual(Q.get_default_profile(10001, None), "u_default")

    def test_invalid_rejected(self):
        with self.assertRaises(ValueError):
            Q.set_default_profile(10001, "ALL CAPS BAD!", None)
        with self.assertRaises(ValueError):
            Q.set_default_profile(0, "ok", None)

    def test_clear(self):
        Q.set_default_profile(10001, "default", None)
        Q.set_default_profile(10001, None, None)
        self.assertIsNone(Q.get_default_profile(10001, None))

    def test_file_mode_600(self):
        Q.set_default_profile(10001, "default", None)
        mode = stat.S_IMODE(os.stat(self._tmp.name).st_mode)
        self.assertEqual(mode, 0o600, f"mode: {oct(mode)}")


class SubscriptionsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
        self._tmp.close()
        os.unlink(self._tmp.name)
        self._patch = patch.object(Q, "_SUBS_FILE", Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        try:
            os.unlink(self._tmp.name)
        except FileNotFoundError:
            pass

    def _sub(self, uid="1000000000000000001", profile=None, job="job_x"):
        return {"userId": uid, "guildId": "2000000000000000001", "profile": profile, "jobId": job, "createdAt": 0}

    def test_round_trip(self):
        self.assertTrue(Q._subs_add(self._sub()))
        rows = Q._subs_read()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["jobId"], "job_x")

    def test_duplicate_is_noop(self):
        self.assertTrue(Q._subs_add(self._sub()))
        self.assertFalse(Q._subs_add(self._sub()))
        self.assertEqual(len(Q._subs_read()), 1)

    def test_remove_by_job_strips_every_profile(self):
        Q._subs_add(self._sub(profile=None))
        Q._subs_add(self._sub(profile="default"))
        Q._subs_add(self._sub(job="job_keep"))
        removed = Q._subs_remove_by_job("1000000000000000001", "job_x")
        self.assertEqual(len(removed), 2)
        self.assertEqual(len(Q._subs_read()), 1)
        self.assertEqual(Q._subs_read()[0]["jobId"], "job_keep")

    def test_invalid_entries_filtered_on_read(self):
        Path(self._tmp.name).write_text(json.dumps([
            {"userId": "bad!!", "jobId": "x"},
            {"userId": "1000000000000000001", "jobId": "ok_x"},
        ]))
        rows = Q._subs_read()
        self.assertEqual(len(rows), 1)

    def test_garbage_file_does_not_crash(self):
        Path(self._tmp.name).write_text("not json {[}")
        self.assertEqual(Q._subs_read(), [])

    def test_file_mode_600(self):
        Q._subs_add(self._sub())
        mode = stat.S_IMODE(os.stat(self._tmp.name).st_mode)
        self.assertEqual(mode, 0o600, f"mode: {oct(mode)}")


if __name__ == "__main__":
    unittest.main()
