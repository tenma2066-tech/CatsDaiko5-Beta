"""自宅Macの見張り・バックアップの受け取り（mac_watch.py と /api/mac/*）。"""
import os
import tempfile
import unittest
from unittest.mock import patch

TMP = tempfile.mkdtemp()
os.environ.setdefault("PAYPAY_DATA_DIR", os.path.join(TMP, "paypay"))

import app as A  # noqa: E402
import mac_watch as M  # noqa: E402

TOKEN = "t" * 40


class MacWatch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {"MAC_LINK_TOKEN": TOKEN, "MAC_WATCH_DIR": self.dir,
                                           "MAC_WATCH_BOT_TOKEN": "", "MAC_WATCH_OWNER_IDS": ""})
        self.env.start()
        self.c = A.app.test_client()

    def tearDown(self):
        self.env.stop()

    def test_token_required(self):
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={}).status_code, 404)
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={}, headers={"X-Mac-Token": "x" * 40}).status_code, 404)
        with patch.dict(os.environ, {"MAC_LINK_TOKEN": ""}):                       # 未設定なら使わない
            self.assertEqual(self.c.post("/api/mac/heartbeat", json={}, headers={"X-Mac-Token": ""}).status_code, 404)
        self.assertEqual(self.c.post("/api/mac/heartbeat", json={"bot": "ok"}, headers={"X-Mac-Token": TOKEN}).status_code, 200)

    def test_down_then_recovered_notifies_once_each(self):
        sent = []
        with patch.object(M, "notify_owner", side_effect=lambda t: sent.append(t) or True):
            t = 1_000_000.0
            M.heartbeat({}, now=t)
            self.assertFalse(M.check(now=t + 60))                                   # まだ平気
            self.assertTrue(M.check(now=t + M.MAC_ALERT_AFTER + 1))                 # 止まった → 1回だけ知らせる
            self.assertFalse(M.check(now=t + M.MAC_ALERT_AFTER + 120))
            self.assertTrue(M.heartbeat({}, now=t + 900)["recovered"])               # 復旧 → 知らせる
            self.assertFalse(M.heartbeat({}, now=t + 960)["recovered"])
        self.assertEqual(len(sent), 2)
        self.assertIn("止まっています", sent[0])
        self.assertIn("復旧", sent[1])

    def test_backup_saved_encrypted_only_and_rotated(self):
        h = {"X-Mac-Token": TOKEN}
        self.assertEqual(self.c.post("/api/mac/backup", data=b"plain text", headers=h).status_code, 400)   # 平文は置かない
        for i in range(M.BACKUP_KEEP + 3):
            with patch.object(M.time, "time", return_value=1_000_000 + i):
                M.save_backup(b"gAAAA" + bytes([i % 250]) * 10, now=1_000_000 + i * 2)
        self.assertEqual(len(list((M._dir() / "backups").glob("*.bin"))), M.BACKUP_KEEP)
        r = self.c.get("/api/mac/backup/latest", headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"gAAAA"))
        self.assertEqual(self.c.get("/api/mac/backup/latest").status_code, 404)    # トークンなしでは取れない
        r = self.c.post("/api/mac/backup", data=b"gAAAA" + b"x" * 100, headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(M.state()["backup_size"], 105)


if __name__ == "__main__":
    unittest.main()
