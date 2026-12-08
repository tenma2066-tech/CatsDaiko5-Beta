#!/usr/bin/env python3
"""VPS に預けたバックアップから、Mac のお店のデータと設定を戻す（Mac が壊れた・買い替えたとき）。

    MAC_WATCH_URL=https://… MAC_LINK_TOKEN=… MAC_BACKUP_KEY=… \\
      .venv/bin/python tools/mac_restore.py --to ~/catsdaiko-host-restore

- いちばん新しいバックアップを VPS から取り出し、MAC_BACKUP_KEY で復号して --to のフォルダに展開する。
  そこに data/（paypay・tsum・puni）と catsdaiko5.env ができる。中身を確かめてから、元の場所に移す
  （data/ → ~/catsdaiko-host/data、catsdaiko5.env → ~/.catsdaiko5.env・権限600、
  xbot/xbot.sqlite3 → ~/catsdaiko-host/xbot/data/（X自動化。常駐を止めてから置きかえる））。
- 既にあるフォルダには書かない（上書き事故を防ぐ）。鍵が違うと復号できずに止まる（何も書かない）。
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from discord_free import maclink  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    a = ap.parse_args()
    dest = Path(a.to).expanduser()
    if dest.exists():
        print("そのフォルダはもうあります。新しいフォルダ名を指定してください。")
        return 1
    url = os.environ["MAC_WATCH_URL"].rstrip("/") + "/api/mac/backup/latest"
    req = urllib.request.Request(url, headers={"X-Mac-Token": os.environ["MAC_LINK_TOKEN"], "User-Agent": "tnshop-mac/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        blob = r.read()
    raw = maclink.decrypt(blob, os.environ["MAC_BACKUP_KEY"])
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        tar.extractall(dest, filter="data")
    env = dest / "catsdaiko5.env"
    if env.exists():
        env.chmod(0o600)
    print(f"戻しました → {dest}（data/ と catsdaiko5.env）。中身を確かめてから元の場所に移してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
