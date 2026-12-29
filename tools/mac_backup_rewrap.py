#!/usr/bin/env python3
"""GitHub Actions 用：控えを開く鍵（MAC_BACKUP_KEY）を、新しい Mac だけが開ける形に包む（.github/workflows/mac-restore.yml）。

- 控えそのものは、別の非公開リポジトリにある（新しい Mac で gh にログインすれば取れる）。足りないのは鍵だけなので、鍵だけを渡す。
- 鍵は、新しい Mac の公開鍵（RSA 3072 以上・入力）で包む。その Mac の秘密鍵でしか開けない（Actions のログ・成果物を見られても読めない）。
- 鍵は一切ログに出さない。出力は out/key.bin だけ。VPS には頼らない（2026-12-29。前は VPS の控えを包み直していた）。
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def wrap(pub_b64: str, key: str) -> bytes:
    pub = serialization.load_pem_public_key(base64.b64decode(pub_b64.strip(), validate=True))
    if not isinstance(pub, rsa.RSAPublicKey) or pub.key_size < 3072 or pub.public_numbers().e != 65537:
        raise ValueError("公開鍵は、RSA 3072 ビット以上にしてください")
    key = key.strip()
    Fernet(key.encode())      # 鍵の形か（空・欠けを、包んで渡さない）
    return pub.encrypt(key.encode(), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))


def main() -> int:
    try:
        sealed = wrap(os.environ.get("NEW_MAC_PUBKEY", ""), os.environ.get("MAC_BACKUP_KEY", ""))
    except Exception as exc:  # noqa: BLE001  わけの文に鍵が混ざらないよう、種類だけを出す
        print(f"包めませんでした（{type(exc).__name__}）。公開鍵の形か、GitHub の MAC_BACKUP_KEY を確かめてください。")
        return 1
    out = Path("out")
    out.mkdir(exist_ok=True)
    (out / "key.bin").write_bytes(sealed)
    print("鍵を包みました")
    return 0


if __name__ == "__main__":
    sys.exit(main())
