"""🎓 Qubena — VEGA Pro に統合された autoqb コマンド群（2026-12-24）。

autoqb サーバ（Node.js、~/ClaudeProjects/Qubena2/autoqb、既定 127.0.0.1:8080）の
HTTP API を Discord 上から叩く。autoqb-bot/index.js (Node) の 14 コマンドを
Python に移植し、VEGA Pro の tree に register する。

- 同じプロセス（VEGA Pro）の中で動く。別 gateway は使わない。
- 許可: `QUBENA_ALLOWED_USER_IDS`（カンマ区切り）または `DISCORD_OWNER_IDS` のユーザだけ。
  どちらも空だと全コマンド拒否のフェイルセーフ。
- live=true の実送信は AUTOQB_ALLOW_TENANT が設定されている時のみ許す。
- 返信はすべて ephemeral（自分以外に見えない）。
- SSE 購読と per-user 既定プロファイルは JSON で永続化（~/.catsdaiko5-qubena-*.json）。

公開関数: `register(bot)` — VegaProBot._commands() から呼ぶ。bot.tree に 14 コマンドを足す。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import aiohttp
import discord
from discord import app_commands


log = logging.getLogger("discord_free.qubena")

# ---- 設定（env） ----------------------------------------------------------------

BASE = (os.environ.get("AUTOQB_URL") or "http://127.0.0.1:8080").rstrip("/")
TOKEN = os.environ.get("AUTOQB_UI_TOKEN") or ""
ALLOW_TENANT = os.environ.get("AUTOQB_ALLOW_TENANT") or ""


def _parse_ids(name: str) -> set[str]:
    return {s.strip() for s in (os.environ.get(name) or "").split(",") if s.strip()}


_ALLOWED = _parse_ids("QUBENA_ALLOWED_USER_IDS") | _parse_ids("DISCORD_OWNER_IDS")


def _is_allowed(uid: int) -> bool:
    return str(uid) in _ALLOWED


# ---- Embed カラー（anti-slop 無彩色スレート） -----------------------------------

EMBED_COLOR = 0x2D3748


# ---- 永続化（per-user 既定プロファイル / 購読） ---------------------------------

_DEFAULTS_FILE = Path.home() / ".catsdaiko5-qubena-defaults.json"
_SUBS_FILE = Path.home() / ".catsdaiko5-qubena-subscriptions.json"

_ID_RE = re.compile(r"^[0-9]{1,32}$")
_PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$", re.IGNORECASE)
_JOB_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001
        log.exception("qubena: read %s failed", path)
        return default


def _write_json_atomic(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _key_for(user_id: str, guild_id: str | None) -> str:
    return f"{guild_id}:{user_id}" if guild_id else user_id


def get_default_profile(user_id: int, guild_id: int | None) -> str | None:
    """autoqb-bot/user-defaults.js と同じ（guildId:userId → userId fallback）セマンティクス。"""
    store = _read_json(_DEFAULTS_FILE, {})
    k1 = _key_for(str(user_id), str(guild_id) if guild_id else None)
    k2 = str(user_id)
    v = store.get(k1) or store.get(k2)
    return v if (isinstance(v, str) and _PROFILE_RE.match(v)) else None


def set_default_profile(user_id: int, profile: str | None, guild_id: int | None) -> None:
    uid = str(user_id)
    if not _ID_RE.match(uid) or int(uid) <= 0:
        raise ValueError("invalid user id")
    if guild_id is not None and not _ID_RE.match(str(guild_id)):
        raise ValueError("invalid guild id")
    if profile is not None and not _PROFILE_RE.match(profile):
        raise ValueError("invalid profile slug")
    store = _read_json(_DEFAULTS_FILE, {})
    k = _key_for(uid, str(guild_id) if guild_id else None)
    if profile is None:
        store.pop(k, None)
    else:
        store[k] = profile
    _write_json_atomic(_DEFAULTS_FILE, store)


# ---- HTTP クライアント ----------------------------------------------------------


class AutoqbError(Exception):
    def __init__(self, status: int, body: dict):
        self.status = status
        self.body = body
        super().__init__(f"autoqb HTTP {status}: {body.get('error') or body.get('raw') or body}")


async def _api(
    path: str,
    *,
    method: str = "GET",
    body: Any = None,
    profile: str | None = None,
    csrf: bool = False,
    timeout_s: float = 20.0,
) -> dict:
    headers = {"authorization": "Bearer " + TOKEN}
    if profile:
        headers["x-autoqb-profile"] = profile
    if csrf:
        headers["x-autoqb-csrf"] = "1"
    data = None
    if body is not None:
        data = json.dumps(body)
        headers["content-type"] = "application/json"
    to = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=to) as s:
        async with s.request(method, BASE + path, headers=headers, data=data) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception:  # noqa: BLE001
                j = {"raw": text[:400]}
            if r.status >= 400:
                raise AutoqbError(r.status, j if isinstance(j, dict) else {"raw": str(j)})
            return j if isinstance(j, dict) else {"raw": j}


# ---- access guard ---------------------------------------------------------------


async def _deny(ia: discord.Interaction) -> bool:
    if not _ALLOWED:
        await ia.response.send_message(
            "このコマンドはまだ許可設定が入っていない（`QUBENA_ALLOWED_USER_IDS` か `DISCORD_OWNER_IDS` が空）。",
            ephemeral=True,
        )
        return True
    if not _is_allowed(ia.user.id):
        await ia.response.send_message("使用権限がありません。", ephemeral=True)
        return True
    return False


def _resolve_profile(ia: discord.Interaction, explicit: str | None) -> str | None:
    """explicit > guild-scoped default > user-only default > None（＝サーバ側既定）。"""
    if explicit:
        return explicit
    return get_default_profile(ia.user.id, ia.guild_id)


# ---- Embed レンダリング ---------------------------------------------------------


def _bar_cells(ok: int, err: int, steps_done: int, declared_max: int | None) -> str:
    """autoqb-bot/watch.js::progressBar の Python 版（round-8 fix 済）。"""
    cells = 20
    ok_n = max(0, int(ok or 0))
    err_n = max(0, int(err or 0))
    steps_n = max(0, int(steps_done or 0))
    outcome = ok_n + err_n
    done = max(steps_n, outcome)
    if done <= 0:
        return ""
    overrun = False
    if declared_max and declared_max > 0:
        total = declared_max
        if done > total:
            total = done
            overrun = True
    else:
        total = done
    ok_c = round((ok_n / total) * cells)
    err_c = round((err_n / total) * cells)
    if err_n > 0 and err_c == 0:
        err_c = 1
    if ok_n > 0 and ok_c == 0:
        ok_c = 1
    if ok_c + err_c > cells:
        over = ok_c + err_c - cells
        if err_c > over:
            err_c -= over
        else:
            need = over - (err_c - 1)
            err_c = 1
            ok_c = max(0, ok_c - need)
    rem = max(0, cells - ok_c - err_c)
    return f"[{'█' * ok_c}{'▓' * err_c}{'·' * rem}] {done}/{total}{'!' if overrun else ''}"


def _safe_slice(s: str, max_units: int) -> str:
    """Python 3 の str は code-point 列なので、ここでの切り詰めは単純に `s[:max_units]` で足りる
    (autoqb-bot/watch.js の surrogate pair 問題は JS = UTF-16 code unit 固有)。
    None などの非 str は素通しして、呼び出し側のフォーマット整形に任せる。"""
    if not isinstance(s, str):
        return s
    return s[:max_units]


# ---- 全 14 コマンドの登録 -------------------------------------------------------


def register(bot: discord.Client) -> None:
    """VegaProBot._commands() から呼ぶ。bot.tree に /qubena_* 14 コマンドを足す。"""

    tree = bot.tree  # type: ignore[attr-defined]

    # ---- /qubena_status -----------------------------------------------------
    @tree.command(name="qubena_status", description="autoqb のテナント / JWT / プロファイルを表示")
    @app_commands.describe(profile="プロファイル id (省略で既定)")
    async def qubena_status(ia: discord.Interaction, profile: Optional[str] = None):
        if await _deny(ia):
            return
        prof = _resolve_profile(ia, profile)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api("/api/status", profile=prof)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        embed = discord.Embed(title="autoqb — プロファイル状態", color=EMBED_COLOR)
        p = r.get("profile") or {}
        allow = r.get("allowSubmit") or {}
        embed.add_field(
            name="プロファイル",
            value=f"`{p.get('id') or '—'}` · {p.get('label') or '—'}",
            inline=False,
        )
        embed.add_field(name="テナント", value=r.get("tenant") or "—", inline=True)
        embed.add_field(name="生徒ID", value=r.get("stid") or "—", inline=True)
        embed.add_field(
            name="JWT 期限",
            value=f"{r.get('jwtExpires') or '—'}\n(fresh: {'no' if r.get('jwtFresh') is False else 'yes'})",
            inline=False,
        )
        embed.add_field(
            name="送信許可",
            value=f"env={'✓' if allow.get('viaEnv') else '✗'} · profile={'✓' if allow.get('viaProfile') else '✗'}",
            inline=False,
        )
        await ia.edit_original_response(embed=embed)

    # ---- /qubena_profiles ---------------------------------------------------
    @tree.command(name="qubena_profiles", description="登録済みプロファイル一覧")
    async def qubena_profiles(ia: discord.Interaction):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api("/api/profiles")
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        profs = r.get("profiles") or []
        DESC_MAX = 4096
        OVERFLOW_SLOT = 80
        lines: list[str] = []
        used = 0
        truncated = 0
        for p in profs:
            line = (
                f"• `{p.get('id')}`"
                + (" *(既定)*" if p.get("isDefault") else "")
                + f" — {p.get('label')} · `{p.get('tenant')}`"
            )
            if used + len(line) + 1 > DESC_MAX - OVERFLOW_SLOT:
                truncated = len(profs) - len(lines)
                break
            lines.append(line)
            used += len(line) + 1
        if truncated:
            lines.append(f"… 他 {truncated} 件は /qubena_profiles で表示しきれません")
        embed = discord.Embed(
            title=f"登録プロファイル ({len(profs)} 件)",
            description=("\n".join(lines) if profs else "(プロファイルなし)"),
            color=EMBED_COLOR,
        )
        await ia.edit_original_response(embed=embed)

    # ---- /qubena_sections ---------------------------------------------------
    @tree.command(name="qubena_sections", description="セクション一覧 (上位 10 件)")
    @app_commands.describe(course="コース (qubena_math 等)", profile="プロファイル id")
    async def qubena_sections(ia: discord.Interaction, course: str, profile: Optional[str] = None):
        if await _deny(ia):
            return
        prof = _resolve_profile(ia, profile)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api(f"/api/sections?course={course}", profile=prof)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        items = (r.get("sections") or [])[:10]
        if not items:
            await ia.edit_original_response(content=f"({course} に section はありませんでした)")
            return
        lines = [
            f"- `{s.get('sectionId')}` {s.get('gradeName') or ''} › {s.get('chapterName') or ''} › {s.get('sectionName')}"
            for s in items
        ]
        await ia.edit_original_response(content="\n".join(lines))

    # ---- /qubena_run (カンマ区切り複数 section、最大 25) ---------------------
    @tree.command(name="qubena_run", description="キューにジョブを投入 (dryRun 既定、カンマ区切りで複数 section)")
    @app_commands.describe(
        section="sectionId (カンマで複数、最大 25)",
        max="最大 step 数 (1-50)",
        profile="プロファイル id",
        live="true で実送信 (AUTOQB_ALLOW_TENANT 必要)",
    )
    async def qubena_run(
        ia: discord.Interaction,
        section: str,
        max: Optional[int] = 5,
        profile: Optional[str] = None,
        live: Optional[bool] = False,
    ):
        if await _deny(ia):
            return
        parts = [p.strip() for p in section.split(",") if p.strip()]
        if not parts:
            await ia.response.send_message("section は 1 つ以上の sectionId を渡して。", ephemeral=True)
            return
        if len(parts) > 25:
            await ia.response.send_message(
                f"section は最大 25 件まで (指定: {len(parts)} 件)。", ephemeral=True
            )
            return
        try:
            ids = [int(p) for p in parts]
        except ValueError:
            await ia.response.send_message(
                f"section に数値以外が混ざっている: `{parts}`", ephemeral=True
            )
            return
        m = max or 5
        if m < 1 or m > 50:
            m = max(1, min(50, m))
        if live and not ALLOW_TENANT:
            await ia.response.send_message(
                "live=true には AUTOQB_ALLOW_TENANT をボット側にも設定してね。", ephemeral=True
            )
            return
        prof = _resolve_profile(ia, profile)
        jobs = [
            {"sectionId": sid, "max": m, "dryRun": not live, "courseCode": "qubena_math"}
            for sid in ids
        ]
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api(
                "/api/queue",
                method="POST",
                csrf=True,
                profile=prof,
                body={"jobs": jobs, "allowTenant": ALLOW_TENANT if live else None},
            )
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        n = len(r.get("jobs") or []) or len(jobs)
        tag = "**LIVE**" if live else "dryRun"
        body = json.dumps(r, ensure_ascii=False, indent=2)[:1800]
        await ia.edit_original_response(content=f"enqueued {n} job ({tag})\n```json\n{body}\n```")

    # ---- /qubena_jobs (Select + Buttons) -------------------------------------
    @tree.command(name="qubena_jobs", description="最近のキュー履歴 (10 件)")
    @app_commands.describe(profile="プロファイル id")
    async def qubena_jobs(ia: discord.Interaction, profile: Optional[str] = None):
        if await _deny(ia):
            return
        prof = _resolve_profile(ia, profile)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api(f"/api/jobs?limit=10", profile=prof)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        items = (r.get("jobs") or [])[:10]
        if not items:
            embed = discord.Embed(
                title="最近のキュー履歴",
                description="(履歴なし)",
                color=EMBED_COLOR,
            )
            await ia.edit_original_response(embed=embed)
            return
        embed = discord.Embed(
            title=f"最近のキュー履歴 ({len(items)} 件)",
            description="\n".join(
                f"• `{j.get('id')}` **{j.get('status')}** · sec=`{j.get('sectionId')}` ·"
                f" ok=`{j.get('okSteps') if j.get('okSteps') is not None else '—'}`"
                f" err=`{j.get('errSteps') if j.get('errSteps') is not None else '—'}`"
                for j in items
            ),
            color=EMBED_COLOR,
        )
        profile_slug = prof or "-"
        view = _JobsView(items, profile_slug)
        await ia.edit_original_response(embed=embed, view=view)

    # ---- /qubena_watch (SSE + ASCII progress bar) ----------------------------
    @tree.command(name="qubena_watch", description="ジョブの進捗を SSE で監視 (ASCII 進捗バー付き)")
    @app_commands.describe(id="job id", timeout="最大待ち秒 (10-600, 既定 120)", profile="プロファイル id")
    async def qubena_watch(
        ia: discord.Interaction,
        id: str,
        timeout: Optional[int] = 120,
        profile: Optional[str] = None,
    ):
        if await _deny(ia):
            return
        if not _JOB_RE.match(id):
            await ia.response.send_message("job id が不正。", ephemeral=True)
            return
        t = max(10, min(600, timeout or 120))
        prof = _resolve_profile(ia, profile)
        await ia.response.defer(ephemeral=True, thinking=True)
        terminal = await _watch_job(ia, prof, id, t)
        if not terminal:
            try:
                await ia.followup.send(f"⏱ watch タイムアウト ({t}s)。", ephemeral=True)
            except discord.HTTPException:
                pass

    # ---- /qubena_subscribe (persistent DM on terminal) -----------------------
    @tree.command(name="qubena_subscribe", description="ジョブ終了時に DM で通知 (永続化)")
    @app_commands.describe(
        id="job id",
        profile="プロファイル id",
        action="add (既定) / remove / list",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add — 購読", value="add"),
            app_commands.Choice(name="remove — 解除", value="remove"),
            app_commands.Choice(name="list — 一覧", value="list"),
        ]
    )
    async def qubena_subscribe(
        ia: discord.Interaction,
        id: str,
        profile: Optional[str] = None,
        action: Optional[app_commands.Choice[str]] = None,
    ):
        if await _deny(ia):
            return
        act = (action.value if action else "add").lower()
        prof = _resolve_profile(ia, profile)
        if act == "list":
            mine = [s for s in _subs_read() if s["userId"] == str(ia.user.id)]
            if not mine:
                await ia.response.send_message("購読中のジョブはありません。", ephemeral=True)
                return
            lines = [f"• `{s['jobId']}` · profile=`{s['profile'] or '(既定)'}`" for s in mine]
            await ia.response.send_message("**購読中のジョブ**\n" + "\n".join(lines), ephemeral=True)
            return
        if act == "remove":
            removed = _subs_remove_by_job(str(ia.user.id), id)
            if not removed:
                await ia.response.send_message(
                    f"購読 `{id}` は見つかりませんでした。", ephemeral=True
                )
                return
            for r in removed:
                _subs_stop_watcher(_sub_key(r))
            await ia.response.send_message(
                f"購読解除: `{id}` ({len(removed)} 件)", ephemeral=True
            )
            return
        if act != "add":
            await ia.response.send_message("action は add / remove / list。", ephemeral=True)
            return
        if not _JOB_RE.match(id):
            await ia.response.send_message("job id が不正。", ephemeral=True)
            return
        # DM 到達性の事前確認
        try:
            await ia.user.create_dm()
        except discord.HTTPException:
            await ia.response.send_message(
                "DM チャンネルが開けません。サーバの DM 設定を確認してください。",
                ephemeral=True,
            )
            return
        sub = {
            "userId": str(ia.user.id),
            "guildId": str(ia.guild_id) if ia.guild_id else None,
            "profile": prof or None,
            "jobId": id,
            "createdAt": int(time.time()),
        }
        added = _subs_add(sub)
        if added:
            _subs_spawn_watcher(bot, sub)
            await ia.response.send_message(
                f"購読を登録しました: `{id}` — 終了時 DM します。", ephemeral=True
            )
        else:
            await ia.response.send_message(f"既に購読済み: `{id}`", ephemeral=True)

    # ---- /qubena_logs -------------------------------------------------------
    @tree.command(name="qubena_logs", description="サーバの最近のログ行 (JSONL tail)")
    @app_commands.describe(lines="行数 (1-200, 既定 30)", grep="この文字列を含む行だけ (大小無視)")
    async def qubena_logs(
        ia: discord.Interaction,
        lines: Optional[int] = 30,
        grep: Optional[str] = None,
    ):
        if await _deny(ia):
            return
        n = max(1, min(200, lines or 30))
        g = (grep or "").lower()
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api(f"/api/logs?n={n}")
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        all_rows = r.get("lines") or []
        rendered: list[str] = []
        for l in all_rows:
            if isinstance(l, dict) and "raw" in l:
                rendered.append(str(l["raw"]))
            else:
                try:
                    rendered.append(json.dumps(l, ensure_ascii=False))
                except Exception:  # noqa: BLE001
                    rendered.append(str(l))
        filtered = [s for s in rendered if g in s.lower()] if g else rendered
        if not filtered:
            await ia.edit_original_response(
                content=(f"(grep にマッチする行なし: `{g}`)" if g else "(ログなし)")
            )
            return
        BUDGET = 1800
        pieces: list[str] = []
        used = 0
        for s in reversed(filtered):
            line = _safe_slice(s, 400)
            add = len(line) + 1
            if used + add > BUDGET:
                break
            pieces.insert(0, line)
            used += add
        dropped = len(filtered) - len(pieces)
        head = f"**logs** · n={n}" + (f" · grep=`{g}` · {len(filtered)} 件" if g else "")
        foot = f"\n… 他 {dropped} 行は長さ制限で省略" if dropped else ""
        await ia.edit_original_response(content=f"{head}\n```\n{chr(10).join(pieces)}\n```{foot}")

    # ---- /qubena_reload / qubena_queue / qubena_cancel / qubena_use / qubena_alert_test / qubena_help / qubena_enroll
    @tree.command(name="qubena_reload", description="profiles/ を再読込 (enroll 後に呼ぶ)")
    async def qubena_reload(ia: discord.Interaction):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api("/api/profiles/reload", method="POST", csrf=True)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        lines = [f"reload ok: {r.get('count')} profiles"]
        if r.get("added"):
            lines.append("  added: " + ", ".join(f"`{x}`" for x in r.get("added") or []))
        if r.get("removed"):
            lines.append("  removed: " + ", ".join(f"`{x}`" for x in r.get("removed") or []))
        await ia.edit_original_response(content="\n".join(lines))

    @tree.command(name="qubena_queue", description="全プロファイル横断のキュー件数")
    async def qubena_queue(ia: discord.Interaction):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api("/api/jobs?limit=1")
        except AutoqbError as e:
            await ia.edit_original_response(content=f"エラー: {e}")
            return
        totals = r.get("counts") or {"pending": 0, "running": 0, "done": 0, "failed": 0}
        by = r.get("countsByProfile") or {}
        names = sorted(by.keys(), key=lambda s: s.lower())
        embed = discord.Embed(
            title="キュー横断",
            description=(
                f"待=`{totals.get('pending', 0)}` · 実=`{totals.get('running', 0)}`"
                f" · 完=`{totals.get('done', 0)}` · 失=`{totals.get('failed', 0)}`"
            ),
            color=EMBED_COLOR,
        )
        FIELD_CAP = 25
        overflow = max(0, len(names) - (FIELD_CAP - 1))
        shown = names[: FIELD_CAP - 1] if overflow else names[:FIELD_CAP]
        for pid in shown:
            c = by[pid]
            embed.add_field(
                name=pid,
                value=(
                    f"待=`{c.get('pending', 0)}` 実=`{c.get('running', 0)}`\n"
                    f"完=`{c.get('done', 0)}` 失=`{c.get('failed', 0)}`"
                ),
                inline=True,
            )
        if overflow:
            embed.add_field(
                name=f"+{overflow} 件省略",
                value=f"合計欄は全 {len(names)} プロファイルを集計済",
                inline=True,
            )
        await ia.edit_original_response(embed=embed)

    @tree.command(name="qubena_cancel", description="実行中または待機中ジョブを割り込みで停止")
    @app_commands.describe(id="job id", profile="プロファイル id")
    async def qubena_cancel(ia: discord.Interaction, id: str, profile: Optional[str] = None):
        if await _deny(ia):
            return
        prof = _resolve_profile(ia, profile)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api(
                f"/api/jobs/{id}/cancel", method="POST", csrf=True, profile=prof
            )
        except AutoqbError as e:
            await ia.edit_original_response(content=f"cancel: {e}")
            return
        await ia.edit_original_response(content=f"cancel 受理: `{id}` → applied={r.get('applied')}")

    @tree.command(name="qubena_use", description="自分の既定プロファイルを設定 (以後 profile 省略時に使う)")
    @app_commands.describe(profile="プロファイル id (空で解除)")
    async def qubena_use(ia: discord.Interaction, profile: Optional[str] = None):
        if await _deny(ia):
            return
        scope = f"このギルド (`{ia.guild_id}`)" if ia.guild_id else "DM"
        await ia.response.defer(ephemeral=True, thinking=True)
        if not profile:
            try:
                set_default_profile(ia.user.id, None, ia.guild_id)
            except ValueError as e:
                await ia.edit_original_response(content=f"use: {e}")
                return
            await ia.edit_original_response(content=f"{scope} の既定プロファイルを解除しました。")
            return
        try:
            r = await _api("/api/profiles")
        except AutoqbError as e:
            await ia.edit_original_response(content=f"use: サーバに届かず — {e}")
            return
        known = [p.get("id") for p in r.get("profiles") or []]
        if profile not in known:
            await ia.edit_original_response(
                content=f"use: プロファイル `{profile}` は未登録。登録済: {', '.join(known) or '(なし)'}"
            )
            return
        try:
            set_default_profile(ia.user.id, profile, ia.guild_id)
        except ValueError as e:
            await ia.edit_original_response(content=f"use: {e}")
            return
        await ia.edit_original_response(
            content=f"{scope} の既定プロファイルを `{profile}` に設定しました。"
        )

    @tree.command(name="qubena_alert_test", description="alert Webhook の疎通確認")
    @app_commands.describe(text="任意のメッセージ")
    async def qubena_alert_test(ia: discord.Interaction, text: Optional[str] = None):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        body = {"kind": "manual_test", "level": "info", "text": text or "qubena bot alert_test"}
        try:
            r = await _api("/api/alert", method="POST", csrf=True, body=body)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"alert: {e}")
            return
        await ia.edit_original_response(content=f"alert 送信: {json.dumps(r, ensure_ascii=False)}")

    @tree.command(name="qubena_help", description="コマンド一覧と現在の既定値")
    async def qubena_help(ia: discord.Interaction):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        default = get_default_profile(ia.user.id, ia.guild_id)
        try:
            r = await _api("/api/profiles")
            profiles_line = (
                ", ".join(f"`{p.get('id')}`{'*' if p.get('isDefault') else ''}" for p in r.get("profiles") or [])
                or "(なし)"
            )
        except AutoqbError:
            profiles_line = "(取得失敗)"
        await ia.edit_original_response(
            content="\n".join(
                [
                    "**Qubena bot コマンド一覧** (VEGA Pro 統合)",
                    "",
                    "— 状態 —",
                    "`/qubena_status` · `/qubena_profiles` · `/qubena_sections` · `/qubena_queue` · `/qubena_jobs` · `/qubena_watch` · `/qubena_logs`",
                    "— 操作 —",
                    "`/qubena_run` (dryRun 既定・カンマで複数 section) · `/qubena_cancel` · `/qubena_reload` · `/qubena_enroll` · `/qubena_alert_test`",
                    "— 購読・個人設定 —",
                    "`/qubena_subscribe` (終了時 DM) · `/qubena_use` (既定プロファイル)",
                    "",
                    f"**あなたの既定プロファイル**: {'`' + default + '`' if default else '(未設定 — サーバ既定)'}",
                    f"**登録プロファイル**: {profiles_line}",
                    f"**AUTOQB_ALLOW_TENANT**: {'`' + ALLOW_TENANT + '`' if ALLOW_TENANT else '(未設定 — live=true 無効)'}",
                    f"**Discord user id**: `{ia.user.id}`",
                ]
            )
        )

    @tree.command(name="qubena_enroll", description="autoqb の Mac 画面で SSO サインインを開始")
    @app_commands.describe(
        id="プロファイル id",
        base="https://<tenant>.qubena.app",
        tenant="tenant スラグ",
        label="表示名 (省略で id)",
        allow_tenant="AUTOQB_ALLOW_TENANT 値 (省略で tenant)",
    )
    async def qubena_enroll(
        ia: discord.Interaction,
        id: str,
        base: str,
        tenant: str,
        label: Optional[str] = None,
        allow_tenant: Optional[str] = None,
    ):
        if await _deny(ia):
            return
        body = {
            "id": id,
            "label": label or id,
            "base": base,
            "tenant": tenant,
            "allowTenant": allow_tenant or tenant,
        }
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            r = await _api("/api/enroll/start", method="POST", csrf=True, body=body)
        except AutoqbError as e:
            await ia.edit_original_response(content=f"enroll 開始に失敗: {e}")
            return
        await ia.edit_original_response(
            content="\n".join(
                [
                    f"**enroll 開始** pid={r.get('pid')} id=`{id}`",
                    "Mac の画面で chromium が開きます — SSO サインインを完了してください。",
                    "完了後、進捗を表示します (最大 5 分)。",
                ]
            )
        )
        # poll /api/enroll/status
        deadline = asyncio.get_running_loop().time() + 5 * 60
        last_done = False
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(3)
            try:
                s = await _api("/api/enroll/status")
            except AutoqbError:
                continue
            if not s.get("done"):
                continue
            last_done = True
            tail = "\n".join([l for l in str(s.get("tail") or "").split("\n") if l][-6:])
            if s.get("exitCode") == 0:
                try:
                    await _api("/api/profiles/reload", method="POST", csrf=True)
                except AutoqbError:
                    pass
                await ia.edit_original_response(
                    content="\n".join(
                        [
                            f"**enroll 完了** id=`{id}` (exit 0) · profiles を再読込しました",
                            f"```\n{tail[:1500]}\n```" if tail else "",
                        ]
                    ).strip()
                )
                return
            await ia.edit_original_response(
                content="\n".join(
                    [
                        f"**enroll 失敗** id=`{id}` exit={s.get('exitCode')}",
                        f"```\n{tail[:1500]}\n```" if tail else "",
                    ]
                ).strip()
            )
            return
        if not last_done:
            await ia.edit_original_response(
                content=f"**enroll タイムアウト** (5 分) · id=`{id}` — Mac 側で chromium が残っていないか確認してください"
            )

    log.warning("qubena: 14 commands registered on VEGA Pro tree")


# ---- /qubena_watch 用 SSE リーダー + render ---------------------------------


async def _watch_job(
    ia: discord.Interaction,
    profile: str | None,
    job_id: str,
    timeout_s: int,
) -> bool:
    """Discord interaction を SSE イベントで更新しながら終端まで待つ。True=terminal。"""
    TERMINAL_KINDS = {"job.done", "job.fail", "job.needs_probe", "job.blocked", "job.interrupted"}
    last: dict[str, Any] = {}
    last_edit_at = 0.0
    pending: Optional[dict] = None
    pending_lock = asyncio.Lock()

    def render() -> str:
        ok = last.get("okSteps") or 0
        err = last.get("errSteps") or 0
        steps = last.get("stepsDone") or 0
        mx = last.get("max")
        bar = _bar_cells(ok, err, steps, mx if isinstance(mx, int) else None)
        rows = [
            f"**{job_id}** {last.get('status') or '(待機)'}",
            f"  `{bar}`" if bar else "",
            f"  steps: {last.get('stepsDone') or '—'}"
            f"  ok: {last.get('okSteps') or '—'}"
            f"  err: {last.get('errSteps') or '—'}",
            f"  last apName: `{last.get('lastApName')}`" if last.get("lastApName") else "",
            f"  last error: {str(last.get('lastError'))[:180]}" if last.get("lastError") else "",
        ]
        return "\n".join(r for r in rows if r)

    async def flush():
        nonlocal last_edit_at, pending
        async with pending_lock:
            if pending is None:
                return
            body = pending
            pending = None
            last_edit_at = time.monotonic()
        try:
            await ia.edit_original_response(content=body["content"])
        except discord.HTTPException as e:
            log.warning("qubena watch edit failed: %s", e)

    async def schedule_edit(content: str):
        nonlocal pending
        async with pending_lock:
            pending = {"content": content}
        since = time.monotonic() - last_edit_at
        if since >= 1.0:
            await flush()
        # else: let the outer loop flush on next tick (simple throttle)

    headers = {"authorization": "Bearer " + TOKEN, "accept": "text/event-stream"}
    if profile:
        headers["x-autoqb-profile"] = profile

    terminal = False
    to = aiohttp.ClientTimeout(total=timeout_s + 5, sock_read=timeout_s + 5)
    try:
        async with aiohttp.ClientSession(timeout=to) as s:
            async with s.get(
                f"{BASE}/api/jobs/{job_id}/stream", headers=headers
            ) as r:
                if r.status != 200:
                    await ia.edit_original_response(content=f"watch: HTTP {r.status}")
                    return False
                buf = ""
                end = asyncio.get_running_loop().time() + timeout_s
                async for chunk in r.content.iter_any():
                    if asyncio.get_running_loop().time() > end:
                        break
                    buf += chunk.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                    while "\n\n" in buf:
                        frame, _, buf = buf.partition("\n\n")
                        kind, data_parts = "message", []
                        for line in frame.split("\n"):
                            if ":" not in line or not line:
                                continue
                            field, _, value = line.partition(":")
                            value = value.lstrip(" ")
                            if field == "event":
                                kind = value
                            elif field == "data":
                                data_parts.append(value)
                        payload: Any = None
                        if data_parts:
                            joined = "\n".join(data_parts)
                            try:
                                payload = json.loads(joined)
                            except json.JSONDecodeError:
                                payload = joined
                        d = payload if isinstance(payload, dict) else {}
                        last.update(
                            {
                                "status": d.get("status") or last.get("status") or kind.replace("job.", ""),
                                "stepsDone": d.get("stepsDone", d.get("step", last.get("stepsDone"))),
                                "okSteps": d.get("okSteps", last.get("okSteps")),
                                "errSteps": d.get("errSteps", last.get("errSteps")),
                                "max": d.get("max", last.get("max")),
                                "lastApName": d.get("apName", last.get("lastApName")),
                                "lastError": d.get("error", last.get("lastError")),
                            }
                        )
                        if kind in TERMINAL_KINDS:
                            terminal = True
                            try:
                                await ia.edit_original_response(content=render())
                            except discord.HTTPException as e:
                                log.warning("qubena watch terminal edit failed: %s", e)
                            return True
                        await schedule_edit(render())
                # stream closed without terminal
    except asyncio.TimeoutError:
        pass
    except aiohttp.ClientError as e:
        try:
            await ia.edit_original_response(content=f"watch: stream error — {e}")
        except discord.HTTPException:
            pass
        return False
    return terminal


# ---- /qubena_jobs の select+button view -------------------------------------


class _JobsView(discord.ui.View):
    def __init__(self, items: list[dict], profile_slug: str):
        super().__init__(timeout=300)
        options = []
        for j in items[:25]:
            jid = str(j.get("id") or "")
            if not jid:
                continue
            options.append(
                discord.SelectOption(
                    label=jid[:100],
                    description=(
                        f"[{j.get('status')}] sec={j.get('sectionId')}"
                        f" ok={j.get('okSteps') if j.get('okSteps') is not None else '-'}"
                        f" err={j.get('errSteps') if j.get('errSteps') is not None else '-'}"
                    )[:100],
                    value=f"{_b64enc(profile_slug)}|{_b64enc(jid)}",
                )
            )
        if options:
            self.add_item(_JobsSelect(options))


class _JobsSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]):
        super().__init__(
            placeholder="ジョブを選ぶ → Watch / Cancel ボタン",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="qubena_jobs_select",
        )

    async def callback(self, ia: discord.Interaction):
        if await _deny(ia):
            return
        try:
            pb64, jb64 = (self.values[0] or "").split("|")
            prof = _b64dec(pb64) or None
            job_id = _b64dec(jb64)
        except Exception:  # noqa: BLE001
            await ia.response.send_message("選択値が壊れています。", ephemeral=True)
            return
        if not job_id:
            await ia.response.send_message("選択値が壊れています。", ephemeral=True)
            return
        row = discord.ui.View(timeout=300)
        row.add_item(_JobsButton("Watch", discord.ButtonStyle.primary, prof, job_id, "watch"))
        row.add_item(_JobsButton("Cancel", discord.ButtonStyle.danger, prof, job_id, "cancel"))
        await ia.response.send_message(
            f"選択: `{job_id}` (profile=`{'(既定)' if prof in (None, '-') else prof}`) — 操作を選んでください",
            view=row,
            ephemeral=True,
        )


class _JobsButton(discord.ui.Button):
    def __init__(
        self,
        label: str,
        style: discord.ButtonStyle,
        profile: str | None,
        job_id: str,
        kind: str,
    ):
        super().__init__(label=label, style=style, custom_id=f"qubena_{kind}|{_b64enc(profile or '-')}|{_b64enc(job_id)}")
        self._profile = profile if profile and profile != "-" else None
        self._job_id = job_id
        self._kind = kind

    async def callback(self, ia: discord.Interaction):
        if await _deny(ia):
            return
        await ia.response.defer(ephemeral=True, thinking=True)
        if self._kind == "cancel":
            try:
                r = await _api(
                    f"/api/jobs/{self._job_id}/cancel",
                    method="POST",
                    csrf=True,
                    profile=self._profile,
                )
            except AutoqbError as e:
                await ia.edit_original_response(content=f"cancel: {e}")
                return
            await ia.edit_original_response(
                content=f"cancel 受理: `{self._job_id}` → applied={r.get('applied')}"
            )
            return
        # watch
        terminal = await _watch_job(ia, self._profile, self._job_id, 120)
        if not terminal:
            try:
                await ia.followup.send("⏱ watch タイムアウト。", ephemeral=True)
            except discord.HTTPException:
                pass


def _b64enc(s: str) -> str:
    return base64.urlsafe_b64encode(str(s).encode("utf-8")).rstrip(b"=").decode("ascii")


def _b64dec(s: str) -> str:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad).decode("utf-8", errors="replace")


# ---- 購読の永続化と watcher ---------------------------------------------------


def _sub_key(sub: dict) -> str:
    return f"{sub.get('userId')}|{sub.get('profile') or '-'}|{sub.get('jobId')}"


def _sub_valid(sub: Any) -> bool:
    if not isinstance(sub, dict):
        return False
    if not _ID_RE.match(str(sub.get("userId") or "")):
        return False
    g = sub.get("guildId")
    if g is not None and not _ID_RE.match(str(g)):
        return False
    p = sub.get("profile")
    if p is not None and not _PROFILE_RE.match(str(p)):
        return False
    if not _JOB_RE.match(str(sub.get("jobId") or "")):
        return False
    return True


def _subs_read() -> list[dict]:
    data = _read_json(_SUBS_FILE, [])
    if not isinstance(data, list):
        return []
    return [s for s in data if _sub_valid(s)]


def _subs_write(rows: list[dict]) -> None:
    _write_json_atomic(_SUBS_FILE, rows)


def _subs_add(sub: dict) -> bool:
    rows = _subs_read()
    k = _sub_key(sub)
    if any(_sub_key(s) == k for s in rows):
        return False
    rows.append(sub)
    _subs_write(rows)
    return True


def _subs_remove_by_job(user_id: str, job_id: str) -> list[dict]:
    rows = _subs_read()
    removed = [s for s in rows if s.get("userId") == user_id and s.get("jobId") == job_id]
    if not removed:
        return []
    kept = [s for s in rows if not (s.get("userId") == user_id and s.get("jobId") == job_id)]
    _subs_write(kept)
    return removed


_SUB_WATCHERS: dict[str, asyncio.Task] = {}


def _subs_stop_watcher(key: str) -> None:
    t = _SUB_WATCHERS.pop(key, None)
    if t:
        t.cancel()


def _subs_spawn_watcher(bot: discord.Client, sub: dict) -> None:
    k = _sub_key(sub)
    if k in _SUB_WATCHERS:
        return
    t = asyncio.create_task(_subs_watcher_loop(bot, sub))
    _SUB_WATCHERS[k] = t


async def _subs_watcher_loop(bot: discord.Client, sub: dict) -> None:
    """24h cap で SSE を張り続け、terminal が来たら DM → 削除 → 停止。"""
    TERMINAL_KINDS = {"job.done", "job.fail", "job.needs_probe", "job.blocked", "job.interrupted"}
    k = _sub_key(sub)
    headers = {"authorization": "Bearer " + TOKEN, "accept": "text/event-stream"}
    if sub.get("profile"):
        headers["x-autoqb-profile"] = sub["profile"]
    to = aiohttp.ClientTimeout(total=24 * 60 * 60, sock_read=24 * 60 * 60)
    reason = "stopped"
    terminal_ev: Optional[dict] = None
    try:
        async with aiohttp.ClientSession(timeout=to) as s:
            async with s.get(
                f"{BASE}/api/jobs/{sub.get('jobId')}/stream", headers=headers
            ) as r:
                if r.status != 200:
                    reason = "error"
                else:
                    buf = ""
                    async for chunk in r.content.iter_any():
                        buf += chunk.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                        while "\n\n" in buf:
                            frame, _, buf = buf.partition("\n\n")
                            kind, data_parts = "message", []
                            for line in frame.split("\n"):
                                if ":" not in line or not line:
                                    continue
                                field, _, value = line.partition(":")
                                value = value.lstrip(" ")
                                if field == "event":
                                    kind = value
                                elif field == "data":
                                    data_parts.append(value)
                            payload: Any = None
                            if data_parts:
                                joined = "\n".join(data_parts)
                                try:
                                    payload = json.loads(joined)
                                except json.JSONDecodeError:
                                    payload = joined
                            if kind in TERMINAL_KINDS:
                                terminal_ev = {"kind": kind, "data": payload if isinstance(payload, dict) else {}}
                                reason = "terminal"
                                break
                    if terminal_ev is None and reason == "stopped":
                        reason = "closed"
    except asyncio.CancelledError:
        reason = "cancelled"
    except asyncio.TimeoutError:
        reason = "timeout"
    except aiohttp.ClientError as e:
        log.warning("qubena sub stream error for %s: %s", k, e)
        reason = "error"
    finally:
        _SUB_WATCHERS.pop(k, None)
        try:
            _subs_remove_by_job(sub["userId"], sub["jobId"])
        except Exception:  # noqa: BLE001
            log.exception("qubena sub cleanup failed for %s", k)
    # notify
    try:
        user = await bot.fetch_user(int(sub["userId"]))
        if terminal_ev:
            d = terminal_ev.get("data") or {}
            msg = "\n".join(
                [
                    f"**autoqb job {terminal_ev['kind'].replace('job.', '')}**",
                    f"  id: `{sub['jobId']}`",
                    f"  profile: `{sub.get('profile') or '(既定)'}`",
                    f"  ok: `{d.get('okSteps') if d.get('okSteps') is not None else '—'}`"
                    f"  err: `{d.get('errSteps') if d.get('errSteps') is not None else '—'}`"
                    f"  steps: `{d.get('stepsDone') if d.get('stepsDone') is not None else '—'}`",
                    f"  last error: {str(d.get('error'))[:180]}" if d.get("error") else "",
                ]
            ).strip()
            await user.send(content=msg)
        elif reason not in ("stopped", "cancelled"):
            await user.send(
                content=(
                    f"**autoqb subscription ended ({reason})**\n  id: `{sub['jobId']}`"
                    f"  profile: `{sub.get('profile') or '(既定)'}`\n"
                    f"  再登録: `/qubena_subscribe id:{sub['jobId']}`"
                )
            )
    except discord.HTTPException as e:
        log.warning("qubena sub DM to %s failed: %s", sub.get("userId"), e)


def resume_subscriptions(bot: discord.Client) -> int:
    """VEGA Pro の on_ready から呼ぶ。保存済み購読を全て再始動する。"""
    cap = int(os.environ.get("QUBENA_SUB_RESUME_CAP") or "100")
    cap = max(1, min(1000, cap))
    rows = _subs_read()[:cap]
    for s in rows:
        _subs_spawn_watcher(bot, s)
    if rows:
        log.warning("qubena: resumed %d subscription(s)", len(rows))
    return len(rows)
