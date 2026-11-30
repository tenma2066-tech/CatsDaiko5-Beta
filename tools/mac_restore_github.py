#!/usr/bin/env python3
"""Mac が壊れて鍵（MAC_BACKUP_KEY）も失ったときの復元：GitHub に預けた鍵で、VPS のバックアップを取り出す。

    .venv/bin/python tools/mac_restore_github.py --to ~/catsdaiko-restore

1. この Mac で使い捨ての鍵の組（RSA）を作る（秘密鍵はこの Mac の --to フォルダから出さない）。
2. GitHub Actions「Mac restore (rewrap backup)」を公開鍵つきで起動する（gh が必要・ログイン済みであること）。
   Actions が VPS のバックアップを GitHub の MAC_BACKUP_KEY で開き、この公開鍵で包み直して成果物にする。
3. 成果物を取り出し、秘密鍵で開いて --to に展開する（data/ と catsdaiko5.env）。中身を確かめてから元の場所に移す。
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

REPO = "tenma2066-tech/CatsDaiko5-Beta"
WORKFLOW = "mac-restore.yml"


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args, "--repo", REPO], check=True, capture_output=True, text=True).stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    a = ap.parse_args()
    dest = Path(a.to).expanduser()
    if dest.exists():
        print("そのフォルダはもうあります。新しいフォルダ名を指定してください。")
        return 1
    dest.mkdir(parents=True, mode=0o700)
    priv = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pub = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    since = time.time()
    gh("workflow", "run", WORKFLOW, "-f", "pubkey=" + base64.b64encode(pub).decode())
    print("GitHub Actions を起動しました。終わるまで待ちます…")
    run_id = None
    for _ in range(120):
        time.sleep(5)
        runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--limit", "5", "--json", "databaseId,status,conclusion,createdAt"))
        mine = [r for r in runs if time.mktime(time.strptime(r["createdAt"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone >= since - 30]
        if mine and mine[0]["status"] == "completed":
            if mine[0]["conclusion"] != "success":
                print("Actions が失敗しました。GitHub の Actions 画面で理由を確かめてください。")
                return 1
            run_id = mine[0]["databaseId"]
            break
    if run_id is None:
        print("時間内に終わりませんでした。")
        return 1
    tmp = dest / ".artifact"
    gh("run", "download", str(run_id), "--name", "mac-backup", "--dir", str(tmp))
    key = priv.decrypt((tmp / "key.bin").read_bytes(),
                       padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    raw = Fernet(key).decrypt((tmp / "backup.bin").read_bytes())
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        tar.extractall(dest, filter="data")
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()
    env = dest / "catsdaiko5.env"
    if env.exists():
        env.chmod(0o600)
    print(f"戻しました → {dest}（data/ と catsdaiko5.env）。中身を確かめてから元の場所に移してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
