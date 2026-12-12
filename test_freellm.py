"""🆓 FreeLLM の見張り（discord_free/freellm.py・2026-12-12）。本物の node は起こさない。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from discord_free import freellm as F


class FreeLLM(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.p = [patch.object(F, "HOME", self.home), patch.object(F, "GATEWAY", self.home / "src/apps/gateway"),
                  patch.object(F, "ENV_FILE", self.home / "run/env"), patch.object(F, "PID_FILE", self.home / "run/pid"),
                  patch.object(F, "LOG_FILE", self.home / "log")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_not_installed_does_nothing(self):
        self.assertFalse(F.installed())
        with patch("subprocess.Popen") as pop:
            self.assertEqual(F.start(), 0)
        pop.assert_not_called()

    def test_start_and_providers(self):
        (self.home / "src/apps/gateway/dist").mkdir(parents=True)
        (self.home / "src/apps/gateway/dist/index.mjs").write_text("")
        (self.home / "run").mkdir()
        F.ENV_FILE.write_text("PORT=3399\nFREELLM_API_KEY=k\nGROQ_API_KEY=g\nGEMINI_API_KEY=\n")
        self.assertEqual(F.providers(), ["Groq"])                       # キーそのものは返さない・空は数えない
        with patch("subprocess.Popen") as pop:
            pop.return_value.pid = os.getpid()                           # 生きているプロセスの番号
            self.assertEqual(F.start(), os.getpid())
            env = pop.call_args.kwargs["env"]
        self.assertEqual(env["HOST"], "127.0.0.1")                      # この Mac の中だけ
        self.assertEqual(env["GROQ_API_KEY"], "g")
        with patch("subprocess.Popen") as pop:
            F.start()                                                     # もう動いていれば起こさない
        pop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
