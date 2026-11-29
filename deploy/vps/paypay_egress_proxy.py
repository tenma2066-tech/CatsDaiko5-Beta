#!/usr/bin/env python3
"""PayPay との通信を、サーバーの「追加IP」から出すための小さな中継（ホストで動かす）。

- app コンテナは http://<追加IP>:x@host.docker.internal:8119 をプロキシとして使う。
  ユーザー名に書いたIPを送信元にして PayPay へつなぐ（CONNECT のみ。中身は https のまま読まない）。
- つなげる先は PayPay と IP 確認用（api.ipify.org）の 443 番だけ。開いたプロキシにはしない。
- 待ち受けは localhost と docker のゲートウェイだけ（公開インターフェースには出さない）。
- 送信元のIPがサーバーに無い（追加IPの割り当て・OSの設定がまだ）ときは 502 を返す。主のIPで代わりにつながない。

標準ライブラリだけで動く。環境変数:
  LISTEN=127.0.0.1,192.168.0.1   待ち受けるアドレス（カンマ区切り）
  PORT=8119
  ALLOW_HOSTS / ALLOW_PORTS / ALLOW_PRIVATE_SOURCE=1   テスト用
"""
from __future__ import annotations

import asyncio
import base64
import errno
import ipaddress
import os
import socket
import sys

PORT = int(os.environ.get("PORT", "8119"))
LISTEN = [a.strip() for a in os.environ.get("LISTEN", "127.0.0.1").split(",") if a.strip()]
ALLOW_HOSTS = tuple(h.strip().lower() for h in os.environ.get("ALLOW_HOSTS", "paypay.ne.jp,api.ipify.org").split(",") if h.strip())
ALLOW_PORTS = {int(p) for p in os.environ.get("ALLOW_PORTS", "443").split(",") if p.strip()}
ALLOW_PRIVATE_SOURCE = os.environ.get("ALLOW_PRIVATE_SOURCE") == "1"
HEAD_LIMIT = 8192
IDLE = 300


def host_allowed(host: str) -> bool:
    h = host.lower().rstrip(".")
    return any(h == a or h.endswith("." + a) for a in ALLOW_HOSTS)


def source_of(headers: dict) -> str | None:
    """Proxy-Authorization（Basic）のユーザー名＝送信元にするIP。"""
    auth = headers.get("proxy-authorization", "")
    if not auth.lower().startswith("basic "):
        return None
    try:
        user = base64.b64decode(auth[6:].strip(), validate=True).decode("utf-8").split(":", 1)[0]
        ip = ipaddress.ip_address(user)
    except ValueError:
        return None
    if ip.version != 4 or not (ip.is_global or ALLOW_PRIVATE_SOURCE):
        return None
    return str(ip)


async def reply(w, code: int, text: str) -> None:
    w.write(f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode("latin-1"))
    try:
        await w.drain()
    finally:
        w.close()


async def pipe(r, w) -> None:
    try:
        while True:
            data = await asyncio.wait_for(r.read(65536), IDLE)
            if not data:
                break
            w.write(data)
            await w.drain()
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        w.close()


async def handle(r, w) -> None:
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 15)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
        w.close()
        return
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[0] != "CONNECT":
        await reply(w, 405, "Method Not Allowed")
        return
    host, _, port = parts[1].rpartition(":")
    host = host.strip("[]")
    if not host or not port.isdigit() or int(port) not in ALLOW_PORTS or not host_allowed(host):
        await reply(w, 403, "Forbidden")
        return
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    src = source_of(headers)
    if not src:
        await reply(w, 407, "Proxy Authentication Required")
        return
    try:
        ur, uw = await asyncio.wait_for(
            asyncio.open_connection(host, int(port), family=socket.AF_INET, local_addr=(src, 0)), 15)
    except OSError as exc:
        if exc.errno == errno.EADDRNOTAVAIL:
            await reply(w, 502, "Source IP Not On This Server")
        else:
            await reply(w, 502, "Bad Gateway")
        return
    except asyncio.TimeoutError:
        await reply(w, 504, "Gateway Timeout")
        return
    w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
    await w.drain()
    await asyncio.gather(pipe(r, uw), pipe(ur, w))


async def main() -> None:
    servers = []
    for addr in LISTEN:
        try:
            servers.append(await asyncio.start_server(handle, addr, PORT, limit=HEAD_LIMIT))
        except OSError as exc:
            print(f"listen {addr}:{PORT} failed: {exc}", file=sys.stderr, flush=True)
    if not servers:
        sys.exit(1)
    print(f"paypay egress proxy: listening on {len(servers)} address(es), port {PORT}", flush=True)
    await asyncio.gather(*(s.serve_forever() for s in servers))


if __name__ == "__main__":
    asyncio.run(main())
