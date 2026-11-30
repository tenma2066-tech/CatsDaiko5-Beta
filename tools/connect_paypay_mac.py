#!/usr/bin/env python3
"""自宅Macで PayPay に接続し、そのまま Mac のお店（Discord ボット）に取り込む（Claude が代わりに動かす用）。

  .venv/bin/python tools/connect_paypay_mac.py --cred <2行のファイル> --otp <SMSリンクを書くファイル>

- --cred：1行目に電話番号、2行目にパスワード。読んだらすぐ消す（コマンドの引数や画面に出さないため）。
- SMS が送られたら「SMS_SENT」と出して、--otp のファイルができるのを待つ（最大15分）。そこに SMS のリンクを書く。
- 取り込みの前に PayPay の受付をオフにする（接続しただけで、お客さんの画面や割引が変わらないように）。
  受付は Discord の管理パネル「🟥 PayPay」→「✅ 受付をオン」で始める。
- トークンは画面に出さない。暗号化して PAYPAY_DATA_DIR に保存（PAYPAY_ENCRYPTION_KEY が必要）。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mint_paypay_token as M  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cred", required=True)
    ap.add_argument("--otp", required=True)
    ap.add_argument("--wait", type=int, default=900)
    a = ap.parse_args()
    with open(a.cred, encoding="utf-8") as f:
        lines = f.read().splitlines()
    os.remove(a.cred)
    phone, password = (lines + ["", ""])[0].strip(), (lines + ["", ""])[1]

    def ask_otp() -> str:
        print("SMS_SENT", flush=True)
        end = time.time() + a.wait
        while time.time() < end:
            if os.path.exists(a.otp):
                with open(a.otp, encoding="utf-8") as f:
                    text = f.read().strip()
                os.remove(a.otp)
                if text:
                    return text
            time.sleep(2)
        raise M.LoginError("otp_timeout", "SMS のリンクを待ちましたが、届きませんでした。最初からやり直してください。")

    os.environ.setdefault("MINT_BROWSER_CHANNEL", "chrome")
    try:
        out = M.mint(phone, password, ask_otp)
    except M.LoginError as exc:
        print("FAILED:", exc.message, flush=True)
        return 1
    import payments
    import paypay_gateway as G
    payments.set_switches({**payments.switches(), "paypay": False}, paypay_billing_on=False)   # 受付はオフのまま
    G.set_mobile_account(out["access_token"], out["refresh_token"], out["device_uuid"])
    res = asyncio.run(G.mobile_verify())
    if not res.get("ok"):
        G.clear_mobile_account()
        print("FAILED: 取り込みましたが確認に失敗したので取り消しました：", res.get("reason"), flush=True)
        return 1
    bal = res.get("balance")
    print("CONNECTED", f"残高 {bal:,}円" if isinstance(bal, int) else "", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
