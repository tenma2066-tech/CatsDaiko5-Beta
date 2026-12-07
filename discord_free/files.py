"""📁 Mac のファイル管理（Discord・管理者だけ・2026-12-07）。

オーナーの依頼「Mac の作業ディレクトリを操作できるツールが欲しい」。決めたこと：Discord のパネル／見る＋受け渡し＋書き換え／ホーム全体。
- 見る：フォルダの一覧（フォルダが先・20件ずつ）・ファイルの中身（文字のファイル・ページ送り）・名前で探す・git の状態。
- 受け渡し：ダウンロード（10MB まで）・アップロード（フォルダへ・置き換え）。
- 書き換え：中身の編集（3,900文字まで）・名前を変える／移す・フォルダを作る・ごみ箱へ（消さない。~/catsdaiko-host/trash に日時つきで移す＝戻せる）。
  上書き・置き換えの前の中身も、ごみ箱に取っておく。書き換え系は、遠隔操作と同じ「暗証番号＋iPhone の6桁」を30分に1回（console.unlocked）。
- 見せないもの：秘密（.env・鍵・トークン・ログイン情報・ブラウザのログイン・移行の鍵 など）。macOS の保護がかかる場所（デスクトップ・書類・ダウンロード・
  ~/Library など）は、触ると固まることがあるので開かない（2026-12-06 に Playwright が ~/Downloads で固まった）。ホームの外には出ない（シンボリックリンクも）。
- 操作は console.audit（~/catsdaiko-host/logs/console_audit.log）に残す。ここは画面を持たない中身（テストしやすいように）。画面は admin.py。
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

HOME = Path(os.environ.get("TNSHOP_FILES_HOME") or Path.home()).resolve()
TRASH_DIR = HOME / "catsdaiko-host" / "trash"
PAGE = 20
PREVIEW = 1700           # 1ページに見せる文字数
EDIT_MAX = 3900          # Discord のフォームに入る長さ（4,000文字）より少し短く
SEND_MAX = 10 * 1024 * 1024
SEARCH_MAX_SCAN = 20000
SEARCH_MAX_HITS = 25
TEXT_SNIFF = 4096

# macOS の保護（触ると許可の画面待ちで固まる・ボットからは読めない）・ほとんどが個人のデータ
TCC_TOP = {"Desktop", "Documents", "Downloads", "Library", "Pictures", "Movies", "Music", ".Trash", "Applications",
           "Public", "Sites"}
# 秘密（中身を見せない・ダウンロード・書き換えもさせない）
SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".docker", ".kube", ".password-store", "Keychains", ".claude", ".codex",
               "xbot-migrate", "profile", "profile-iphone"}
SECRET_NAME = re.compile(r"(^\.env$|\.env$|^\.env\.|\.pem$|\.key$|\.p12$|\.pfx$|^id_(rsa|ed25519|ecdsa|dsa)|\.enc$|^\.netrc$|"
                         r"^\.git-credentials$|^credentials|token|secret|password|passwd|^hosts\.yml$|^\.npmrc$|^\.pypirc$|"
                         r"cookies|login_token|\.vncpass)", re.I)


class FileError(Exception):
    pass


def resolve(path: str | Path) -> Path:
    """ホームの中の、本当の場所（~ も可・シンボリックリンクはたどってからホームの中か確かめる）。"""
    raw = str(path or "~").strip()
    if raw.startswith("~"):
        p = HOME / raw[1:].lstrip("/")
    else:
        p = Path(raw)
        if not p.is_absolute():
            p = HOME / p
    real = Path(os.path.realpath(p))
    if real != HOME and HOME not in real.parents:
        raise FileError("ホームの外は開けません。")
    return real


def show(p: Path) -> str:
    """画面に出す場所（~/…）。"""
    return "~" if p == HOME else "~/" + str(p.relative_to(HOME))


def why_blocked(p: Path) -> str:
    """開けない理由（空なら開ける）。"""
    rel = p.relative_to(HOME).parts if p != HOME else ()
    if rel and rel[0] in TCC_TOP:
        return "macOS の保護がかかっている場所なので開けません（デスクトップ・書類・ダウンロード・Library など）。"
    for part in rel:
        if part in SECRET_DIRS:
            return "秘密（鍵・ログイン情報など）が入っている場所なので開けません。"
    if rel and SECRET_NAME.search(rel[-1]):
        return "秘密（鍵・トークン・パスワードなど）のファイルなので開けません。"
    return ""


def check(p: Path) -> Path:
    why = why_blocked(p)
    if why:
        raise FileError(why)
    return p


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n}"


def when(ts: float) -> str:
    return time.strftime("%m/%d %H:%M", time.localtime(ts))


# ---------------------------------------------------------------- 見る
def listdir(path, hidden: bool = False) -> list[dict]:
    d = check(resolve(path))
    if not d.is_dir():
        raise FileError("フォルダではありません。")
    out = []
    try:
        names = os.listdir(d)
    except PermissionError:
        raise FileError("このフォルダは読めません（権限）。") from None
    for name in names:
        if not hidden and name.startswith("."):
            continue
        p = d / name
        try:
            st = os.lstat(p)
        except OSError:
            continue
        is_dir = stat.S_ISDIR(st.st_mode) or (stat.S_ISLNK(st.st_mode) and os.path.isdir(p))
        real = Path(os.path.realpath(p))
        inside = real == HOME or HOME in real.parents      # シンボリックリンクがホームの外を指していれば開けない
        blocked = (not inside) or bool(why_blocked(p)) or bool(why_blocked(real))
        out.append({"name": name, "dir": is_dir, "size": st.st_size, "mtime": st.st_mtime, "blocked": blocked,
                    "link": stat.S_ISLNK(st.st_mode)})
    out.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    return out


def entry_line(e: dict) -> str:
    icon = "🔒" if e["blocked"] else ("📁" if e["dir"] else "📄")
    tail = "" if e["dir"] else f"　{human(e['size'])}"
    return f"{icon} {e['name']}{'/' if e['dir'] else ''}{tail}　{when(e['mtime'])}"


def is_text(p: Path) -> bool:
    with open(p, "rb") as f:
        head = f.read(TEXT_SNIFF)
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start > len(head) - 4   # 最後の文字が途中で切れただけ


def info(path) -> dict:
    p = check(resolve(path))
    if not p.exists():
        raise FileError("見つかりません。")
    st = p.stat()
    return {"path": p, "name": p.name, "dir": p.is_dir(), "size": st.st_size, "mtime": st.st_mtime,
            "text": (not p.is_dir()) and st.st_size <= 5 * 1024 * 1024 and is_text(p)}


def read_page(path, page: int = 0) -> tuple[str, int]:
    """文字のファイルの1ページ（PREVIEW 文字ずつ）。戻り値 (中身, 全ページ数)。"""
    i = info(path)
    if i["dir"] or not i["text"]:
        raise FileError("文字のファイルではないので、中身は表示できません（ダウンロードはできます）。")
    text = i["path"].read_text(encoding="utf-8", errors="replace")
    pages = max(1, -(-len(text) // PREVIEW))
    page = max(0, min(page, pages - 1))
    return text[page * PREVIEW:(page + 1) * PREVIEW], pages


def read_all(path) -> str:
    i = info(path)
    if i["dir"] or not i["text"]:
        raise FileError("文字のファイルではありません。")
    return i["path"].read_text(encoding="utf-8", errors="replace")


def for_download(path) -> Path:
    i = info(path)
    if i["dir"]:
        raise FileError("フォルダはダウンロードできません（中のファイルを1つずつ）。")
    if i["size"] > SEND_MAX:
        raise FileError(f"大きすぎます（{human(i['size'])}）。Discord で送れるのは {human(SEND_MAX)} までです。")
    return i["path"]


def search(path, pattern: str, hidden: bool = False) -> list[Path]:
    """名前の一部で探す（大文字小文字は区別しない・* と ? も使える）。開けない場所は飛ばす。"""
    import fnmatch
    base = check(resolve(path))
    pat = str(pattern or "").strip()
    if not pat:
        raise FileError("探す名前を入れてください。")
    glob = pat if any(c in pat for c in "*?") else f"*{pat}*"
    hits, scanned = [], 0
    for root, dirs, files in os.walk(base):
        r = Path(root)
        dirs[:] = [d for d in dirs if (hidden or not d.startswith(".")) and d not in (".git", "node_modules", ".venv", "__pycache__")
                   and not why_blocked(r / d)]
        for name in dirs + files:
            scanned += 1
            if fnmatch.fnmatch(name.lower(), glob.lower()) and not why_blocked(r / name):
                hits.append(r / name)
                if len(hits) >= SEARCH_MAX_HITS:
                    return hits
        if scanned > SEARCH_MAX_SCAN:
            break
    return hits


def git_status(path) -> str:
    p = check(resolve(path))
    d = p if p.is_dir() else p.parent
    try:
        root = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if root.returncode != 0:
        return ""
    top = Path(root.stdout.strip())
    st = subprocess.run(["git", "-C", str(top), "status", "-sb"], capture_output=True, text=True, timeout=15).stdout
    log = subprocess.run(["git", "-C", str(top), "log", "--oneline", "-5"], capture_output=True, text=True, timeout=15).stdout
    return f"📦 {show(top)}\n{st.strip()[:1200]}\n\n最近のコミット：\n{log.strip()[:600]}"


# ---------------------------------------------------------------- 書き換え（呼ぶ側で 暗証番号＋6桁 を確かめてから）
def _to_trash(p: Path, tag: str = "") -> Path:
    """ごみ箱（~/catsdaiko-host/trash/日時/元の場所）へ移す・写す。戻せるように元の場所の形を残す。"""
    dest = TRASH_DIR / (time.strftime("%Y%m%d-%H%M%S") + (f"-{tag}" if tag else "")) / p.relative_to(HOME)
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def backup(p: Path) -> Path | None:
    """上書きの前の中身を、ごみ箱に写しておく。"""
    if not p.exists() or p.is_dir():
        return None
    dest = _to_trash(p, "before")
    shutil.copy2(p, dest)
    return dest


def write_text(path, text: str) -> str:
    p = check(resolve(path))
    if p.is_dir():
        raise FileError("フォルダには書けません。")
    if p.exists() and not is_text(p):
        raise FileError("文字のファイルではないので、ここでは書き換えられません（置き換えを使ってください）。")
    if len(text) > 200_000:
        raise FileError("長すぎます。")
    bk = backup(p)
    tmp = p.with_name(p.name + ".tnshop-tmp")
    tmp.write_text(text, encoding="utf-8")
    if p.exists():
        shutil.copymode(p, tmp)
    os.replace(tmp, p)
    return f"✏️ {show(p)} を保存しました" + (f"（前の中身は {show(bk)}）" if bk else "") + "。"


def safe_name(name: str) -> str:
    name = str(name or "").strip()
    if not name or name in (".", "..") or "/" in name or "\x00" in name or len(name) > 200:
        raise FileError("名前が正しくありません（/ は使えません）。")
    return name


def save_upload(folder, name: str, data: bytes, replace: bool = False) -> str:
    d = check(resolve(folder))
    if not d.is_dir():
        raise FileError("フォルダではありません。")
    p = check(d / safe_name(name))
    if len(data) > 100 * 1024 * 1024:
        raise FileError("大きすぎます。")
    if p.exists() and p.is_dir():
        raise FileError("同じ名前のフォルダがあります。")
    if p.exists() and not replace:
        raise FileError(f"{p.name} はもうあります（置き換えるならファイルの画面の「📤 置き換え」から）。")
    bk = backup(p)
    tmp = p.with_name(p.name + ".tnshop-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return f"📤 {show(p)} を{'置き換えました' if bk else '置きました'}（{human(len(data))}）" + (f"・前のものは {show(bk)}" if bk else "") + "。"


def mkdir(folder, name: str) -> str:
    d = check(resolve(folder))
    p = check(d / safe_name(name))
    if p.exists():
        raise FileError("もうあります。")
    p.mkdir()
    return f"📁 {show(p)} を作りました。"


def rename(path, new: str) -> str:
    """名前を変える（名前だけなら同じフォルダの中で・~/… や a/b なら、そこへ移す）。"""
    p = check(resolve(path))
    if p == HOME:
        raise FileError("ホームは動かせません。")
    new = str(new or "").strip()
    if not new:
        raise FileError("新しい名前を入れてください。")
    if new.startswith(("~", "/")):
        dest = resolve(new)                      # ~/a/b・/Users/… の形（ホームの外なら resolve が断る）
    elif "/" in new:
        dest = resolve(str(p.parent / new))      # いまのフォルダから見た a/b の形
    else:
        dest = p.parent / safe_name(new)         # 名前だけ
    check(dest)
    if dest.exists():
        raise FileError(f"{show(dest)} はもうあります。")
    if not dest.parent.is_dir():
        raise FileError("移す先のフォルダがありません。")
    os.rename(p, dest)
    return f"🏷 {show(p)} → {show(dest)}"


def trash(path) -> str:
    p = check(resolve(path))
    if p == HOME or p in (TRASH_DIR, HOME / "catsdaiko-host", HOME / "ClaudeProjects"):
        raise FileError("この場所はごみ箱に入れられません。")
    if TRASH_DIR in p.parents:
        raise FileError("もうごみ箱の中です。")
    dest = _to_trash(p, "trash")
    shutil.move(str(p), str(dest))
    return f"🗑 {show(p)} をごみ箱へ移しました（{show(dest)}・戻すときは「🏷 名前を変える／移す」で元の場所へ）。"
