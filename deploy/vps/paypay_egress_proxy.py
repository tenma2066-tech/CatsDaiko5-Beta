#!/usr/bin/env python3
"""PayPay との通信を、サーバーの「追加IP」から出すための小さな中継（ホストで動かす）。

- app コンテナは http://<追加IP>:x@host.docker.internal:8119 をプロキシとして使う。
  ユーザー名に書いたIPを送信元にして PayPay へつなぐ（CONNECT のみ。中身は https のまま読まない）。
- つなげる先は PayPay と IP 確認用（api.ipify.org）の 443 番だけ。開いたプロキシにはしない。
- 待ち受けは localhost と docker のゲートウェイだけ（公開インターフェースには出さない）。
- 送信元のIPがサーバーに無い（追加IPの割り当て・OSの設定がまだ）ときは 502 を返す。主のIPで代わりにつながない。
- クラウドでは公開IPがサーバーのネットワークに直接入らず、内側のアドレス（プライベート）から外に出るときに
  公開IPへ変わることがある。そのときは、サーバー内のアドレスを1つずつ試し、外から見て指定の公開IPになる
  アドレスを探して送信元にする（結果は10分覚える）。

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
import http.client
import socket
import ssl
import subprocess
import sys
import threading
import time

PORT = int(os.environ.get("PORT", "8119"))
LISTEN = [a.strip() for a in os.environ.get("LISTEN", "127.0.0.1").split(",") if a.strip()]
ALLOW_HOSTS = tuple(h.strip().lower() for h in os.environ.get("ALLOW_HOSTS", "paypay.ne.jp,api.ipify.org").split(",") if h.strip())
ALLOW_PORTS = {int(p) for p in os.environ.get("ALLOW_PORTS", "443").split(",") if p.strip()}
ALLOW_PRIVATE_SOURCE = os.environ.get("ALLOW_PRIVATE_SOURCE") == "1"
HEAD_LIMIT = 8192
IDLE = 300


IP_CHECK_HOST = os.environ.get("IP_CHECK_HOST", "api.ipify.org")
SKIP_IFACES = ("lo", "docker", "br-", "veth")
_map: dict = {}            # 公開IP -> (送信元にするサーバー内のアドレス or None, 有効期限)
_map_lock = threading.Lock()


def local_addresses() -> list[tuple[str, str]]:
    """サーバーにある IPv4 アドレス（インターフェース名, アドレス）。docker・ループバックは除く。"""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 4 and f[2] == "inet" and not f[1].startswith(SKIP_IFACES):
            found.append((f[1], f[3].split("/")[0]))
    return found


def bindable(addr: str) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((addr, 0))
        return True
    except OSError:
        return False


def observed_ip(local: str) -> str | None:
    """このアドレスから外へ出たとき、外から見えるIP。"""
    try:
        conn = http.client.HTTPSConnection(IP_CHECK_HOST, 443, timeout=8, source_address=(local, 0),
                                           context=ssl.create_default_context())
        conn.request("GET", "/", headers={"User-Agent": "catsdaiko-egress-check"})
        r = conn.getresponse()
        text = r.read(64).decode("ascii", "replace").strip()
        conn.close()
        ipaddress.ip_address(text)
        return text if r.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None


def resolve_source(public: str) -> str | None:
    """指定の公開IPで外へ出られる、サーバー内の送信元アドレス。見つからなければ None。"""
    if bindable(public):   # 公開IPがそのままサーバーに入っている
        return public
    addrs = local_addresses()
    now = time.time()
    with _map_lock:
        hit = _map.get(public)
        if hit and hit[1] > now:
            return hit[0]
    found = None
    for _, a in addrs:
        if observed_ip(a) == public:
            found = a
            break
    with _map_lock:
        _map[public] = (found, now + (600 if found else 60))
    return found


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
    local = await asyncio.to_thread(resolve_source, src)
    if not local:
        await reply(w, 502, "Source IP Not On This Server")
        return
    try:
        ur, uw = await asyncio.wait_for(
            asyncio.open_connection(host, int(port), family=socket.AF_INET, local_addr=(local, 0)), 15)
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
