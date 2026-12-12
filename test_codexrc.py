"""📱 Codex のリモート操作の常駐（discord_free/codexrc.py・2026-12-12）。本物の codex は動かさない。"""
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from discord_free import codexrc as C


class CodexRC(unittest.TestCase):
    def test_running_checks_socket(self):
        with tempfile.TemporaryDirectory() as d:
            sock = Path(d) / "s.sock"
            with patch.object(C, "SOCK", sock):
                self.assertFalse(C.running())                           # 窓口が無い
                srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                srv.bind(str(sock))
                srv.listen(1)
                try:
                    self.assertTrue(C.running())                        # つながる＝動いている
                finally:
                    srv.close()

    def test_start_and_pair(self):
        out = SimpleNamespace(stdout="This machine is available for remote control as MacBook-Air.local.\n", stderr="", returncode=0)
        with patch("subprocess.run", return_value=out) as run:
            self.assertIn("available for remote control", C.start())
            self.assertEqual(run.call_args.args[0][1:], ["remote-control", "start"])
        pair = SimpleNamespace(stdout="Pairing code: AB12-CD34\n", stderr="", returncode=0)
        with patch.object(C, "running", return_value=True), patch("subprocess.run", return_value=pair):
            self.assertEqual(C.pair(), "AB12-CD34")


class Launchd(unittest.TestCase):
    def test_managed_when_plist_exists(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.plist"
            with patch.object(C, "DAEMON_PLIST", f):
                self.assertFalse(C.launchd_managed())
                f.write_text("x")
                self.assertTrue(C.launchd_managed())


if __name__ == "__main__":
    unittest.main()
