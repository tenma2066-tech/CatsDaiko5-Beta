"""📁 Mac のファイル管理（discord_free/files.py と Discord の画面）。本物のホームには触らない（一時フォルダをホームに見立てる）。"""
import asyncio
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import files as F
from discord_free import support as S


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(os.path.realpath(self.tmp.name)) / "home"
        self.home.mkdir()
        self.p = [patch.object(F, "HOME", self.home), patch.object(F, "TRASH_DIR", self.home / "catsdaiko-host" / "trash")]
        for x in self.p:
            x.start()
        (self.home / "proj").mkdir()
        (self.home / "proj" / "a.txt").write_text("こんにちは\n" * 10)
        (self.home / "proj" / "bin.dat").write_bytes(b"\x00\x01\x02" * 10)
        (self.home / "proj" / ".hidden").write_text("x")
        (self.home / "proj" / ".env").write_text("TOKEN=secret")
        (self.home / "Desktop").mkdir()
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "id_ed25519").write_text("KEY")

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()


class Paths(Base):
    def test_resolve_stays_in_home(self):
        self.assertEqual(F.resolve("~"), self.home)
        self.assertEqual(F.resolve("~/proj"), self.home / "proj")
        self.assertEqual(F.resolve("proj/a.txt"), self.home / "proj" / "a.txt")
        for bad in ("/etc", "~/../..", "~/proj/../../.."):
            with self.assertRaises(F.FileError, msg=bad):
                F.resolve(bad)
        os.symlink("/etc", self.home / "out")
        with self.assertRaises(F.FileError):
            F.resolve("~/out")                                                     # リンクでホームの外へは出ない

    def test_blocked(self):
        self.assertIn("macOS", F.why_blocked(self.home / "Desktop"))
        self.assertIn("macOS", F.why_blocked(self.home / "Library" / "Keychains"))
        for p in (self.home / ".ssh" / "id_ed25519", self.home / "proj" / ".env", self.home / ".catsdaiko5.env",
                  self.home / "catsdaiko-host" / "xbot" / "data" / "profile-iphone" / "x", self.home / "a" / "server.key",
                  self.home / "catsdaiko-host" / "xbot-migrate" / "priv.pem", self.home / "x" / "api_token.txt",
                  self.home / ".claude" / "settings.json"):
            self.assertIn("秘密", F.why_blocked(p), p)
        self.assertEqual(F.why_blocked(self.home / "proj" / "a.txt"), "")
        with self.assertRaises(F.FileError):
            F.read_page("~/proj/.env")
        with self.assertRaises(F.FileError):
            F.listdir("~/Desktop")


class Look(Base):
    def test_listdir(self):
        names = [e["name"] for e in F.listdir("~")]
        self.assertEqual(names[:2], ["Desktop", "proj"])                                # フォルダが先
        self.assertTrue(next(e for e in F.listdir("~") if e["name"] == "Desktop")["blocked"])
        inside = [e["name"] for e in F.listdir("~/proj")]
        self.assertNotIn(".hidden", inside)                                            # 隠しファイルは、頼んだときだけ
        hid = {e["name"]: e for e in F.listdir("~/proj", hidden=True)}
        self.assertIn(".hidden", hid)
        self.assertTrue(hid[".env"]["blocked"])
        os.symlink("/etc", self.home / "proj" / "etc")
        self.assertTrue({e["name"]: e for e in F.listdir("~/proj")}["etc"]["blocked"])   # ホームの外を指すリンク

    def test_read_and_binary(self):
        text, pages = F.read_page("~/proj/a.txt")
        self.assertTrue(text.startswith("こんにちは"))
        self.assertEqual(pages, 1)
        (self.home / "proj" / "big.txt").write_text("あ" * (F.PREVIEW * 2 + 5))
        self.assertEqual(F.read_page("~/proj/big.txt", 2)[1], 3)
        self.assertFalse(F.info("~/proj/bin.dat")["text"])
        with self.assertRaises(F.FileError):
            F.read_page("~/proj/bin.dat")

    def test_search_skips_blocked(self):
        (self.home / "Desktop" / "a.txt").write_text("x")
        hits = F.search("~", "a.txt")
        self.assertEqual(hits, [self.home / "proj" / "a.txt"])
        self.assertEqual(F.search("~", "*.dat"), [self.home / "proj" / "bin.dat"])
        self.assertEqual(F.search("~", "id_ed"), [])

    def test_download_limit(self):
        with patch.object(F, "SEND_MAX", 10):
            with self.assertRaises(F.FileError):
                F.for_download("~/proj/a.txt")
        with self.assertRaises(F.FileError):
            F.for_download("~/proj")

    def test_git_status(self):
        subprocess.run(["git", "init", "-q", str(self.home / "proj")], check=True)
        self.assertIn("proj", F.git_status("~/proj/a.txt"))
        self.assertEqual(F.git_status("~"), "")


class Change(Base):
    def test_write_keeps_backup(self):
        msg = F.write_text("~/proj/a.txt", "新しい中身")
        self.assertEqual((self.home / "proj" / "a.txt").read_text(), "新しい中身")
        bks = list((self.home / "catsdaiko-host" / "trash").rglob("a.txt"))
        self.assertEqual(len(bks), 1)
        self.assertTrue(bks[0].read_text().startswith("こんにちは"))                    # 前の中身は残る
        self.assertIn("前の中身", msg)
        with self.assertRaises(F.FileError):
            F.write_text("~/proj/bin.dat", "x")

    def test_upload_new_and_replace(self):
        F.save_upload("~/proj", "new.bin", b"abc")
        self.assertEqual((self.home / "proj" / "new.bin").read_bytes(), b"abc")
        with self.assertRaises(F.FileError):
            F.save_upload("~/proj", "new.bin", b"zzz")                                 # 置き換えは明示したときだけ
        F.save_upload("~/proj", "new.bin", b"zzz", replace=True)
        self.assertEqual((self.home / "proj" / "new.bin").read_bytes(), b"zzz")
        for bad in ("", "..", "a/b", ".env", "x.pem"):
            with self.assertRaises(F.FileError, msg=bad):
                F.save_upload("~/proj", bad, b"1")

    def test_mkdir_rename_move(self):
        F.mkdir("~/proj", "sub")
        self.assertTrue((self.home / "proj" / "sub").is_dir())
        F.rename("~/proj/a.txt", "b.txt")
        self.assertTrue((self.home / "proj" / "b.txt").exists())
        F.rename("~/proj/b.txt", "sub/c.txt")
        self.assertTrue((self.home / "proj" / "sub" / "c.txt").exists())
        F.rename("~/proj/sub/c.txt", "~/d.txt")
        self.assertTrue((self.home / "d.txt").exists())
        for bad in ("/etc/x", "~/../x", "~/Desktop/x", "~/proj/bin.dat"):
            with self.assertRaises(F.FileError, msg=bad):
                F.rename("~/d.txt", bad)
        with self.assertRaises(F.FileError):
            F.rename("~", "x")

    def test_trash(self):
        msg = F.trash("~/proj/bin.dat")
        self.assertFalse((self.home / "proj" / "bin.dat").exists())
        self.assertTrue(list((self.home / "catsdaiko-host" / "trash").rglob("bin.dat")))
        self.assertIn("ごみ箱", msg)
        for bad in ("~", "~/catsdaiko-host"):
            with self.assertRaises(F.FileError):
                F.trash(bad)


class UI(Base):
    def _ia(self, owner=True, unlocked=0):
        settings = S.Settings(os.path.join(self.tmp.name, "s.json"))
        client = SimpleNamespace(cfg=SimpleNamespace(owners={1}), settings=settings)
        return SimpleNamespace(user=SimpleNamespace(id=1 if owner else 2), client=client,
                               response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), send_modal=AsyncMock(),
                                                        defer=AsyncMock(), is_done=lambda: False),
                               followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())

    def test_open_dir_and_file(self):
        from discord_free import admin
        ia = self._ia()
        asyncio.run(admin.fs_open(ia, "~/proj"))
        text = ia.response.send_message.await_args.args[0]
        self.assertIn("~/proj", text)
        self.assertIn("a.txt", text)
        v = ia.response.send_message.await_args.kwargs["view"]
        labels = [getattr(c, "label", None) for c in v.children]
        self.assertIn("📤 アップロード", labels)
        ia2 = self._ia()
        asyncio.run(admin.fs_open(ia2, "~/proj/a.txt"))                                  # ファイルを指せばファイルの画面
        self.assertIn("```", ia2.response.send_message.await_args.args[0])

    def test_writes_need_unlock(self):
        from discord_free import admin
        ia = self._ia()
        with patch.object(admin.console, "unlocked", return_value=0):
            asyncio.run(admin.fs_do(ia, "ごみ箱へ", F.trash, self.home / "proj" / "a.txt"))
        self.assertTrue((self.home / "proj" / "a.txt").exists())                        # 暗証番号なしでは何もしない
        self.assertIn("暗証番号", ia.response.send_message.await_args.args[0])
        ia2 = self._ia()
        with patch.object(admin.console, "unlocked", return_value=1200), patch.object(admin.console, "audit") as au:
            asyncio.run(admin.fs_do(ia2, "ごみ箱へ", F.trash, self.home / "proj" / "a.txt"))
        self.assertFalse((self.home / "proj" / "a.txt").exists())
        au.assert_called_once()                                                          # 記録に残す
        ia3 = self._ia(owner=False)
        with patch.object(admin.console, "unlocked", return_value=1200):
            asyncio.run(admin.fs_do(ia3, "ごみ箱へ", F.trash, self.home / "proj" / "bin.dat"))
        self.assertTrue((self.home / "proj" / "bin.dat").exists())                      # 管理者以外は断る

    def test_panel_registered(self):
        from discord_free import admin, core
        from discord_free import bot as B
        self.assertIn("files", core.PANEL_KINDS)
        self.assertIn("files", B.PRIVATE_KINDS)                                         # 管理者だけのチャンネルにしか置かない
        v = admin.VIEWS["files"]()
        keys = {c.custom_id.split(":")[-1] for c in v.children}
        self.assertEqual(keys, {"home", "repo", "host", "find", "goto", "trash", "git"})
        self.assertTrue(all("fs_" + k in admin.ACTIONS for k in keys))                    # どのボタンにも処理がある


if __name__ == "__main__":
    unittest.main()
