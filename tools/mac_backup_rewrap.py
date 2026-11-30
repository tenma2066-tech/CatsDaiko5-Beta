#!/usr/bin/env python3
"""GitHub Actions 用：VPS に預けた Mac のバックアップを、新しい Mac だけが開ける形に包み直す（.github/workflows/mac-restore.yml）。

- VPS から最新のバックアップを取り出し（MAC_LINK_TOKEN）、MAC_BACKUP_KEY で開く。
- 新しい鍵 K を作って中身を K で暗号化し、K は新しい Mac の公開鍵（RSA・入力）で暗号化する。
  公開鍵で包んだものは、新しい Mac の秘密鍵でしか開けない（Actions のログ・成果物を見られても中身は読めない）。
- 中身・鍵は一切ログに出さない。出力は out/backup.bin と out/key.bin だけ。
"""
from __future__ import annotations

import base64
import os
import sys
import urllib.request
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


def main() -> int:
    pub_b64 = os.environ.get("NEW_MAC_PUBKEY", "").strip()
    pub = serialization.load_pem_public_key(base64.b64decode(pub_b64))
    url = "https://" + os.environ["SITE_DOMAIN"].strip().strip("/") + "/api/mac/backup/latest"
    req = urllib.request.Request(url, headers={"X-Mac-Token": os.environ["MAC_LINK_TOKEN"], "User-Agent": "tnshop-restore/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        blob = r.read()
    raw = Fernet(os.environ["MAC_BACKUP_KEY"].encode()).decrypt(blob)
    k = Fernet.generate_key()
    out = Path("out")
    out.mkdir(exist_ok=True)
    (out / "backup.bin").write_bytes(Fernet(k).encrypt(raw))
    (out / "key.bin").write_bytes(pub.encrypt(k, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)))
    print(f"包み直しました（{len(raw):,}バイト）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
