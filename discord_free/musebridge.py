"""🤝 Muse Bridge（2026-12-07）：リモートの AI「Muse」と、お店の Mac をつなぐ連絡口。

オーナーの決めたこと：「Codex の仕組み＋（Mac の Claude が）普段やっている操作」。
- **コードの変更は Codex と同じ**：Muse は CatsDaiko5-Beta に PR（向き先 discord-free）を出すだけ。CI がテスト。マージはオーナー。
  Muse に「Mac のファイルを直接書き換えて push する」道具は渡さない。
- **運用は非公開リポジトリ tenma2066-tech/muse-bridge で受け渡す**（Mac では ~/catsdaiko-host/muse-bridge）。
  Muse が `requests/inbox/<id>.json` に {id, tool, input, reason} を置く → お店のボットが1分ごとに取り込む。
  - 見るだけの道具（状態・ログ・コードを読む・探す・git・テスト・見るだけの台帳の操作）は、すぐ実行して `results/<id>.md` に書いて push。
  - 状態を変えるもの（台帳の変える操作・Mac のコマンド・反映 deploy）は、Discord の「🤝｜muse」に承認カード → オーナーが ✅ のときだけ実行。
    コマンドと反映は、さらに 暗証番号＋iPhone の6桁（30分）。お金・ログイン・遠隔操作（管理AI と同じく CHANGE_DENY・money・console）は受け付けない。
  - `status/latest.md` に、ボットの状態の要約を30分ごとに置く（Muse の引き継ぎ用）。結果・状態は伏せ字（adminai.redact）を通す。
- 道具は管理AI（adminai.py）のものをそのまま使う（同じ守り・同じ伏せ字）。Muse の入力は信用しない（形・長さ・名前を確かめる）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

REMOTE = "https://github.com/tenma2066-tech/muse-bridge.git"
REPO_DIR = Path(os.environ.get("MUSE_BRIDGE_DIR") or (Path.home() / "catsdaiko-host" / "muse-bridge"))
SHOP_REPO = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$")
REQ_MAX_BYTES = 60_000
PER_TICK = 5             # 1回の取り込みで扱うお願いの数
PER_HOUR = 60            # 1時間に受け付けるお願いの数（使いすぎ・暴走よけ）
WAIT_MAX = 10            # 承認待ちにしておける数
STATUS_EVERY = 30 * 60
DEPLOY_TEST_TIMEOUT = 1500

# 道具の振り分け（管理AI と同じ名前・同じ入力）
AUTO = frozenset({"bot_status", "list_operations", "run_view_operation", "read_log", "read_source", "search_source", "git_info", "run_tests"})
APPROVE_OP = "request_change_operation"            # 台帳の「変える操作」（オーナーの ✅）
APPROVE_EXEC = frozenset({"run_shell", "deploy", "register_ssh_key"})  # Mac で動かす・SSH の鍵の登録（✅＋暗証番号）
ALWAYS_ASK = frozenset({"register_ssh_key"})       # 承認なしモードでも、必ずオーナーに聞く（入口の鍵なので）
NOT_FOR_MUSE = frozenset({"edit_file", "create_file", "commit_and_push"})   # コードは PR で（Codex と同じ）
TOOLS = AUTO | {APPROVE_OP} | APPROVE_EXEC

STATE_JA = {"done": "✅ 完了", "error": "⚠️ エラー", "waiting": "⏳ オーナーの承認待ち", "rejected": "❌ オーナーが断った",
            "refused": "🚫 受け付けない"}


class BridgeError(Exception):
    pass


# ---------------------------------------------------------------- git
def _git(*args, timeout: int = 60, cwd: Path | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=str(cwd or REPO_DIR), capture_output=True, text=True, timeout=timeout,
                           env={**{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")},
                                "GIT_TERMINAL_PROMPT": "0"})
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "git が時間内に終わりませんでした"


def ready() -> bool:
    return (REPO_DIR / ".git").is_dir()


def clone() -> str:
    if ready():
        return "もう取ってあります。"
    REPO_DIR.parent.mkdir(parents=True, exist_ok=True)
    code, out = _git("clone", "-q", REMOTE, str(REPO_DIR), cwd=REPO_DIR.parent, timeout=120)
    if code:
        raise BridgeError("muse-bridge を取れませんでした：" + out[-300:])
    return "取りました。"


def pull() -> str:
    code, out = _git("pull", "-q", "--rebase", "--autostash")
    if code:
        raise BridgeError("muse-bridge の取り込みに失敗：" + out[-300:])
    return out


def remote_changed() -> bool:
    """GitHub の muse-bridge に、まだ取り込んでいない新しいコミットがあるか（軽い確かめ：ls-remote だけ）。"""
    code, out = _git("ls-remote", "origin", "HEAD", timeout=20)
    if code or not out.strip():
        return False
    remote = out.split()[0]
    return remote != _git("rev-parse", "HEAD")[1].strip()


def commit_push(message: str) -> bool:
    """変わったものがあればコミットして push（ぶつかったら取り込み直して1回だけやり直す）。"""
    _git("add", "-A")
    if _git("diff", "--cached", "--quiet")[0] == 0:
        return False
    _git("-c", "user.name=TN SHOP Mac", "-c", "user.email=mac@tnshop.invalid", "commit", "-q", "-m", message[:200])
    for _ in range(2):
        code, out = _git("push", "-q", timeout=90)
        if code == 0:
            return True
        _git("pull", "-q", "--rebase", "--autostash")
    raise BridgeError("muse-bridge に push できませんでした：" + out[-300:])


# ---------------------------------------------------------------- お願い
def inbox() -> list[Path]:
    d = REPO_DIR / "requests" / "inbox"
    return sorted(p for p in d.glob("*.json") if p.is_file()) if d.is_dir() else []


def parse(path: Path) -> dict:
    """お願いを読む（形がおかしければ BridgeError）。"""
    if path.stat().st_size > REQ_MAX_BYTES:
        raise BridgeError("お願いのファイルが大きすぎます（60KB まで）。")
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise BridgeError("JSON として読めません。") from None
    if not isinstance(d, dict):
        raise BridgeError("JSON のオブジェクトにしてください。")
    rid = str(d.get("id") or path.stem)
    if not ID_RE.match(rid) or rid != path.stem:
        raise BridgeError("id は英数字・-・_ の60文字までで、ファイル名（.json の前）と同じにしてください。")
    tool = str(d.get("tool") or "")
    inp = d.get("input") if isinstance(d.get("input"), dict) else {}
    reason = " ".join(str(d.get("reason") or "").split())[:300]
    return {"id": rid, "tool": tool, "input": inp, "reason": reason}


def classify(req: dict, view_ops: dict, change_ops: dict) -> tuple[str, str]:
    """('auto' | 'approve' | 'refuse', 理由)。Muse の書いたこと（risk など）は信用せず、ここで決める。"""
    tool = req["tool"]
    if tool in NOT_FOR_MUSE:
        return "refuse", "ファイルの書き換え・コミットは Muse からは受け付けません。コードは CatsDaiko5-Beta に PR（向き先 discord-free）で出してください。"
    if tool not in TOOLS:
        return "refuse", f"「{tool}」という道具はありません（TOOLS.md を見てください）。"
    if tool == "run_view_operation":
        name = str(req["input"].get("name") or "")
        if name not in view_ops:
            return "refuse", f"「{name}」は、見るだけの操作の一覧にありません（operations.md を見てください）。"
        return "auto", ""
    if tool in AUTO:
        return "auto", ""
    if tool == APPROVE_OP:
        name = str(req["input"].get("name") or "")
        if name not in change_ops:
            return "refuse", f"「{name}」は Muse から頼める操作ではありません（お金・ログイン・遠隔操作・見え方などは、オーナーが管理パネルから行います）。"
        return "approve", ""
    if tool == "register_ssh_key":
        from discord_free import musessh
        err = musessh.check_key(req["input"].get("public_key"))
        return ("refuse", err) if err else ("approve", "")
    if tool == "run_shell":
        from discord_free import adminai
        cmd = str(req["input"].get("command") or "")
        if not cmd.strip() or len(cmd) > 2000:
            return "refuse", "コマンドが空か、長すぎます。"
        if adminai.SECRET_PATH.search(cmd):
            return "refuse", "秘密のファイルに触れるコマンドは受け付けません。"
        return "approve", ""
    return "approve", ""   # deploy


def write_result(rid: str, tool: str, state: str, text: str, reason: str = "") -> Path:
    from discord_free import adminai
    d = REPO_DIR / "results"
    d.mkdir(parents=True, exist_ok=True)
    body = adminai.redact(str(text or ""))[:60_000].replace("```", "ˋˋˋ")
    p = d / f"{rid}.md"
    p.write_text(f"# {rid}\n\n- 道具：`{tool}`\n- 状態：{STATE_JA.get(state, state)}\n- 時刻：{time.strftime('%Y-%m-%d %H:%M:%S')}（日本時間）\n"
                 + (f"- お願いの理由：{reason}\n" if reason else "") + f"\n## 結果\n\n```text\n{body}\n```\n", encoding="utf-8")
    return p


def move(path: Path, where: str) -> Path:
    d = REPO_DIR / "requests" / where
    d.mkdir(parents=True, exist_ok=True)
    dest = d / path.name
    shutil.move(str(path), str(dest))
    return dest


def waiting(rid: str) -> dict | None:
    p = REPO_DIR / "requests" / "waiting" / f"{rid}.json"
    if not ID_RE.match(rid) or not p.exists():
        return None
    return parse(p)


def waiting_count() -> int:
    d = REPO_DIR / "requests" / "waiting"
    return len(list(d.glob("*.json"))) if d.is_dir() else 0


def write_status(text: str) -> None:
    from discord_free import adminai
    d = REPO_DIR / "status"
    d.mkdir(parents=True, exist_ok=True)
    (d / "latest.md").write_text(f"# TN SHOP の状態（{time.strftime('%Y-%m-%d %H:%M')} 日本時間・30分ごと）\n\n"
                                 + adminai.redact(text)[:20_000] + "\n", encoding="utf-8")


def write_operations(reg) -> None:
    """Muse が使える台帳の操作の一覧（見るだけ・頼めるもの）を operations.md に。"""
    from discord_free import adminai
    view, change = adminai.operations(reg)
    lines = ["# 台帳の操作（Muse から使えるもの）", "", "自動で出しています（お店のボットが起動したとき）。引数は `args: [{\"name\": …, \"value\": …}]` で渡します。", "",
             "## 見るだけ（`run_view_operation`・すぐ実行）"]
    for o in view.values():
        lines.append(f"- `{o.name}` — {o.label}" + (f"（引数：{'、'.join(a.name for a in o.args)}）" if o.args else ""))
    lines += ["", "## 状態を変える（`request_change_operation`・オーナーの ✅ が要る）"]
    for o in change.values():
        lines.append(f"- `{o.name}` — {o.label}" + (f"（引数：{'、'.join(f'{a.name}＝{a.label}' for a in o.args)}）" if o.args else ""))
    (REPO_DIR / "operations.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 反映（Mac の Claude が普段やっている手順）
def pending_commits() -> str:
    """まだ本番に入っていない、マージ済みのコミット（承認カードに出す）。"""
    _git("fetch", "-q", "origin", "discord-free", cwd=SHOP_REPO, timeout=120)
    return _git("log", "--oneline", "HEAD..origin/discord-free", cwd=SHOP_REPO)[1]


def deploy() -> str:
    """discord-free をマージ済みの分まで取り込む（fast-forward のみ）→ テスト全部 → 通ったら安全再起動を頼む。"""
    code, out = _git("fetch", "-q", "origin", "discord-free", cwd=SHOP_REPO, timeout=120)
    if code:
        return "⚠️ 取得できませんでした：" + out[-300:]
    branch = _git("branch", "--show-current", cwd=SHOP_REPO)[1]
    if branch != "discord-free":
        return f"⚠️ 本番の作業場所のブランチが discord-free ではありません（{branch}）。止めました。"
    before = _git("rev-parse", "--short", "HEAD", cwd=SHOP_REPO)[1]
    code, out = _git("merge", "--ff-only", "origin/discord-free", cwd=SHOP_REPO, timeout=120)
    if code:
        return "⚠️ 取り込めませんでした（fast-forward できない・ローカルの変更とぶつかる）：" + out[-400:]
    after = _git("rev-parse", "--short", "HEAD", cwd=SHOP_REPO)[1]
    if before == after:
        return f"新しいコミットはありません（{after}）。再起動もしていません。"
    log = _git("log", "--oneline", f"{before}..{after}", cwd=SHOP_REPO)[1]
    try:
        t = subprocess.run(["bash", "tools/run_tests.sh"], cwd=str(SHOP_REPO), capture_output=True, text=True, timeout=DEPLOY_TEST_TIMEOUT)
        tail = (t.stdout + t.stderr).strip()[-1500:]
        passed = t.returncode == 0 and "すべて成功" in tail
    except subprocess.TimeoutExpired:
        passed, tail = False, "テストが時間内に終わりませんでした。"
    if not passed:
        return (f"⚠️ {before}→{after} を取り込みましたが、**テストが通らなかったので再起動していません**（いま動いているのは前のコードのまま）。\n"
                f"取り込んだコミット：\n{log}\n\nテストの最後：\n{tail}")
    (Path.home() / "catsdaiko-host" / "restart.request").touch()
    return f"✅ {before}→{after} を取り込み、テストが全部通ったので安全再起動を頼みました（実行中の注文が終わってから再起動）。\n取り込んだコミット：\n{log}"
