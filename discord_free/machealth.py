"""Mac の健康診断（10分ごと）：電源・充電・スリープ・CPU・メモリ・ディスク・熱・Tor を見て、危なければ判断して動く。

- collect()：macOS の標準コマンド（pmset・sysctl・memory_pressure・ps）だけで調べる（追加のインストール不要）。
- judge()：調べた値から「注意（warn）」「危険（crit）」を決める。Discord に触らない関数（テストしやすい）。
- 危険のときの自動の判断（戻せることだけ）：
  - 電池だけで動いていて残り15%以下 → 電源が落ちて実行中の代行が途中で止まらないよう、3ゲームの新しい注文を一時停止。
  - ディスクの空きが1GB未満 → 同じく一時停止（注文の台帳・ログが書けなくなる前に）。
  - 元に戻ったら（電源につながる／残り30%以上・空き2GB以上）自動で再開。ただし自分で止めたものだけ（管理者が止めたものは触らない）。
- それ以外（CPU が高い・メモリが足りない・熱・スリープの設定・Tor）は、管理者に知らせるだけ。
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import time

GAMES = ("nyanko", "tsum", "puni")
BATT_CRIT, BATT_WARN, BATT_OK = 15, 30, 30
DISK_CRIT_GB, DISK_WARN_GB, DISK_OK_GB = 1.0, 5.0, 2.0
PAUSE_MSG = "お店のサーバー（Mac）の電源・容量の問題で、新しいご注文を一時停止しています。復旧したら自動で再開します。"


def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_batt(text: str) -> dict:
    """pmset -g batt → 残り%・電源につながっているか・充電中か。"""
    out: dict = {"ac": "AC Power" in text}
    m = re.search(r"(\d+)%;\s*([a-zA-Z ]+);", text)
    if m:
        out["pct"] = int(m.group(1))
        out["state"] = m.group(2).strip()          # charged / charging / discharging / AC attached など
    return out


def parse_pmset(text: str) -> dict:
    def val(key):
        m = re.search(rf"^\s*{key}\s+(\d+)", text, re.M)
        return int(m.group(1)) if m else None
    return {"sleep_disabled": val("SleepDisabled"), "sleep": val("sleep"), "lowpower": val("lowpowermode")}


def parse_swap(text: str) -> float | None:
    m = re.search(r"used = ([\d.]+)M", text)
    return float(m.group(1)) if m else None


def collect(vps_ok: bool | None = None) -> dict:
    h: dict = {"at": time.time()}
    h.update(parse_batt(_run("pmset", "-g", "batt")))
    h.update(parse_pmset(_run("pmset", "-g")))
    therm = _run("pmset", "-g", "therm")
    h["thermal_warning"] = bool(re.search(r"(thermal|performance) warning level\s*[:=]?\s*[1-9]", therm, re.I)) or \
        bool(re.search(r"CPU_Speed_Limit\s*=\s*([0-7]?\d)\b", therm))
    try:
        h["load1"], h["load5"], h["load15"] = os.getloadavg()
    except OSError:
        pass
    h["ncpu"] = os.cpu_count() or 1
    m = re.search(r"free percentage:\s*(\d+)%", _run("memory_pressure"))
    if m:
        h["mem_free_pct"] = int(m.group(1))
    h["swap_mb"] = parse_swap(_run("sysctl", "-n", "vm.swapusage"))
    du = shutil.disk_usage(os.path.expanduser("~"))
    h["disk_free_gb"] = round(du.free / 1e9, 1)
    rss = _run("ps", "-o", "rss=", "-p", str(os.getpid())).strip()
    h["bot_mem_mb"] = round(int(rss) / 1024) if rss.isdigit() else None
    boot = re.search(r"sec = (\d+)", _run("sysctl", "-n", "kern.boottime"))
    if boot:
        h["uptime_days"] = round((time.time() - int(boot.group(1))) / 86400, 1)
    try:   # Tor（ツムのログイン用）が動いているか
        with socket.create_connection(("127.0.0.1", 9050), timeout=2):
            h["tor"] = True
    except OSError:
        h["tor"] = False
    h["vps_ok"] = vps_ok
    return h


def judge(h: dict) -> list[tuple[str, str, str]]:
    """(レベル, 種類, 文)。レベルは crit（危険・自動で動く）か warn（注意・知らせるだけ）。"""
    out = []
    pct, ac = h.get("pct"), h.get("ac")
    if pct is not None and not ac:
        if pct <= BATT_CRIT:
            out.append(("crit", "battery", f"🪫 電池だけで動いていて、残り **{pct}%** です。電源につないでください（新しい注文を一時停止します）。"))
        elif pct <= BATT_WARN:
            out.append(("warn", "battery", f"🔋 電池だけで動いています（残り {pct}%）。電源ケーブルが抜けていないか確かめてください。"))
        else:
            out.append(("warn", "unplugged", f"🔌 電源から外れています（電池 {pct}%）。"))
    disk = h.get("disk_free_gb")
    if disk is not None:
        if disk < DISK_CRIT_GB:
            out.append(("crit", "disk", f"💾 ディスクの空きが **{disk}GB** しかありません（新しい注文を一時停止します）。"))
        elif disk < DISK_WARN_GB:
            out.append(("warn", "disk", f"💾 ディスクの空きが少なくなっています（{disk}GB）。"))
    load, n = h.get("load5"), h.get("ncpu") or 1
    if load is not None and load > n * 1.5:
        out.append(("warn", "cpu", f"🔥 CPU がずっと忙しい状態です（負荷 {load:.1f}／{n}コア）。代行が遅くなっている可能性があります。"))
    mem = h.get("mem_free_pct")
    if mem is not None and mem < 10:
        out.append(("warn", "memory", f"🧠 メモリの空きが少ないです（{mem}%）。動きが重くなる可能性があります。"))
    if (h.get("swap_mb") or 0) > 4000:
        out.append(("warn", "swap", f"🧠 メモリが足りず、ディスクで代用しています（{h['swap_mb']:.0f}MB）。"))
    if (h.get("bot_mem_mb") or 0) > 2000:
        out.append(("warn", "botmem", f"🧠 お店のプログラムがメモリを多く使っています（{h['bot_mem_mb']}MB）。再起動すると戻ります。"))
    if h.get("thermal_warning"):
        out.append(("warn", "thermal", "🌡 Mac が熱くなって、性能を落としています。風通しを確かめてください。"))
    if h.get("sleep_disabled") == 0:
        out.append(("warn", "sleep", "😴 「スリープしない」設定が外れています。蓋を閉じると止まるおそれがあります。"))
    if h.get("tor") is False:
        out.append(("warn", "tor", "🧅 Tor が止まっています（ツムツムのログインが画像認証で詰まりやすくなります）。"))
    if h.get("vps_ok") is False:
        out.append(("warn", "vps", "🔗 VPS（見張り・バックアップ）に届いていません。"))
    return out


def should_pause(h: dict) -> bool:
    return any(level == "crit" for level, _k, _t in judge(h))


def can_resume(h: dict) -> bool:
    """止めた理由が解消したか（少し余裕を持って戻す。すぐ止めたり戻したりを繰り返さない）。"""
    pct, ac, disk = h.get("pct"), h.get("ac"), h.get("disk_free_gb")
    power_ok = ac or pct is None or pct >= BATT_OK
    disk_ok = disk is None or disk >= DISK_OK_GB
    return bool(power_ok and disk_ok)


def summary(h: dict) -> str:
    """1行の要約（VPS の見張りにも送る）。"""
    parts = []
    if h.get("pct") is not None:
        parts.append(f"電池{h['pct']}%{'・電源' if h.get('ac') else '・電池のみ'}")
    if h.get("load5") is not None:
        parts.append(f"負荷{h['load5']:.1f}/{h.get('ncpu')}")
    if h.get("mem_free_pct") is not None:
        parts.append(f"メモリ空き{h['mem_free_pct']}%")
    if h.get("disk_free_gb") is not None:
        parts.append(f"空き{h['disk_free_gb']}GB")
    return "・".join(parts)


def report(h: dict, findings: list, paused: bool) -> str:
    """管理パネルに出す詳しい報告。"""
    when = time.strftime("%m/%d %H:%M", time.localtime(h.get("at") or time.time()))
    lines = [f"**{when} の診断**"]
    if h.get("pct") is not None:
        lines.append(f"🔋 電池 {h['pct']}%（{h.get('state', '')}）・{'🔌 電源につながっています' if h.get('ac') else '⚠️ 電池だけで動いています'}")
    lines.append("😴 スリープしない設定：" + ("✅ オン" if h.get("sleep_disabled") == 1 else "⚠️ オフ" if h.get("sleep_disabled") == 0 else "不明")
                 + ("・省電力モード：オン" if h.get("lowpower") == 1 else ""))
    if h.get("load5") is not None:
        lines.append(f"⚙️ CPU の負荷 {h['load1']:.1f} / {h['load5']:.1f} / {h['load15']:.1f}（{h.get('ncpu')}コア。1・5・15分平均）")
    if h.get("mem_free_pct") is not None:
        lines.append(f"🧠 メモリの空き {h['mem_free_pct']}%・ディスク代用 {h.get('swap_mb') or 0:.0f}MB・お店のプログラム {h.get('bot_mem_mb') or '?'}MB")
    lines.append(f"💾 ディスクの空き {h.get('disk_free_gb')}GB")
    lines.append("🌡 熱：" + ("⚠️ 性能を落としています" if h.get("thermal_warning") else "✅ 問題なし"))
    lines.append("🧅 Tor：" + ("✅ 動いています" if h.get("tor") else "⚠️ 止まっています")
                 + "・🔗 VPS：" + ("✅ 届いています" if h.get("vps_ok") else "⚠️ 届いていません" if h.get("vps_ok") is False else "未設定"))
    if h.get("uptime_days") is not None:
        lines.append(f"⏱ 連続稼働 {h['uptime_days']}日")
    lines.append("")
    if findings:
        lines += [t for _lv, _k, t in findings]
    else:
        lines.append("✅ 問題は見つかりませんでした。")
    if paused:
        lines.append("⏸ **いま自動で新しい注文を止めています**（直ったら自動で再開します）。")
    return "\n".join(lines)
