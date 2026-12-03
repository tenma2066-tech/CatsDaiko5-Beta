"""VPS の新しい管理画面（売上表と、Discord と同じ操作）。計画は discord-free の docs/PLAN_PANELS_VPS.md の計画2。

- ログインは今の管理画面と同じ（ADMIN_PASSWORD のパスコード → 2段階認証の6桁。失敗が続くと10分待ち）。セッションも共通。
- 売上表：Mac のボットが送ってくる売上のまとめ（admin_link.cache の sales）を表にする。CSV も出せる。
- 操作：Mac から届いた操作の一覧（catalog）で入力欄を作る。押すと admin_link.enqueue で頼み、Mac が台帳で実行して結果を返す。
  お金・遠隔操作・PayPay のログインは、Discord と同じ遠隔操作の暗証番号＋iPhone の6桁を入れる（確かめるのは Mac 側）。
- 2026-12-02 に古い管理画面を消して、/admin をこちらにした（/admin2 は /admin へ転送）。
"""
from __future__ import annotations

import csv
import datetime
import hmac
import io
import secrets
import time

from flask import Blueprint, Response, jsonify, redirect, render_template, request, session

import term_link

import admin_2fa
import admin_link
import site_config

bp = Blueprint("admin_v2", __name__)
BASE = "/admin"
JST = datetime.timezone(datetime.timedelta(hours=9))
TABS = (("sales", "💰 売上"), ("ops", "🛠 操作"), ("log", "📜 結果"), ("settings", "⚙️ 設定"))
KIND_JA = {"view": "見る", "change": "変える", "money": "お金", "console": "遠隔操作"}


def _A():
    import app
    return app


def _when(ts) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts), JST).strftime("%m/%d %H:%M") if ts else "—"
    except (TypeError, ValueError, OSError):
        return "—"


def _csrf() -> str:
    return session.setdefault("admin_csrf", secrets.token_urlsafe(32))


def _flash(msg: str) -> None:
    session["admin2_flash"] = msg


# ---------------------------------------------------------------- 画面
@bp.get(BASE)
def page():
    A = _A()
    msg = session.pop("admin2_flash", "")
    if not A._is_admin():
        return render_template("admin2.html", login=True, waiting=A._admin_2fa_waiting(), csrf=_csrf(), msg=msg,
                               base=BASE, shop=site_config.SHOP_NAME)
    tab = request.args.get("tab", "sales")
    if tab not in dict(TABS):
        tab = "sales"
    cat = admin_link.catalog()
    groups: dict[str, list] = {}
    for o in cat:
        groups.setdefault(o.get("group_label") or o.get("group") or "その他", []).append(o)
    focus = request.args.get("cmd", "")
    unlocked = True
    tfa = {"on": admin_2fa.enabled(),
           "setup": admin_2fa.pending("admin", site_config.SHOP_NAME) if unlocked and not admin_2fa.enabled() else None}
    return render_template("admin2.html", login=False, csrf=_csrf(), msg=msg, base=BASE, shop=site_config.SHOP_NAME,
                           tab=tab, tabs=TABS, mac=admin_link.mac_state(), sales=admin_link.sales_view(), groups=groups,
                           cmds=admin_link.recent(30), focus=focus, when=_when, kind_ja=KIND_JA, tfa=tfa)


@bp.get("/admin2")
def old_path():
    """1回目のデプロイで使っていた場所（ブックマーク用）。"""
    return redirect(BASE + ("?" + request.query_string.decode() if request.query_string else ""))


@bp.post(BASE)
def post():
    A = _A()
    if not hmac.compare_digest(request.form.get("csrf", "").encode(), _csrf().encode()):
        return "不正なリクエストです。", 403
    action = request.form.get("action", "")
    ip = A._client_ip()
    if action == "unlock":
        if A._too_many_fails("admin:" + ip) or A._too_many_fails("admin:*", 30):
            _flash("失敗が続いたので、10分ほど待ってください。")
        elif A.ADMIN_PASSWORD and hmac.compare_digest(request.form.get("passcode", "").encode(), A.ADMIN_PASSWORD.encode()):
            if admin_2fa.enabled():
                session["admin_2fa_at"] = time.time()
                A._audit("login_step1", "", "パスコードが合いました（6桁の入力待ち・新しい管理画面）")
            else:
                A._admin_login()
                A._audit("login", "", "ログインしました（新しい管理画面）")
        else:
            A._note_fail("admin:" + ip)
            A._note_fail("admin:*")
            A._audit("login_failed", "", "パスコードが違いました（新しい管理画面）")
            _flash("管理者パスコードが違うか、設定されていません。")
        return redirect(BASE)
    if action == "unlock_2fa":
        if not A._admin_2fa_waiting():
            session.pop("admin_2fa_at", None)
            _flash("時間が過ぎました。もう一度パスコードから入れてください。")
        elif A._too_many_fails("admin:" + ip) or A._too_many_fails("admin:*", 30):
            _flash("失敗が続いたので、10分ほど待ってください。")
        elif admin_2fa.verify(request.form.get("code", "")):
            A._admin_login()
            A._audit("login", "", "ログインしました（2段階認証・新しい管理画面）")
        else:
            A._note_fail("admin:" + ip)
            A._note_fail("admin:*")
            A._audit("login_failed", "", "6桁の番号が違いました（新しい管理画面）")
            _flash("6桁の番号が違います（30秒ごとに変わります。同じ番号は一度しか使えません）。")
        return redirect(BASE)
    if action == "unlock_cancel":
        session.pop("admin_2fa_at", None)
        return redirect(BASE)
    if not A._is_admin():
        return "管理者モードが必要です。", 403
    if action == "logout":
        A._admin_logout()
        return redirect(BASE)
    if action == "term_open":   # 🖥 ターミナルを開く（Mac の台帳の con_web_open・二段構え）
        def num(k, d, lo, hi):
            try:
                return str(max(lo, min(int(request.form.get(k) or d), hi)))
            except ValueError:
                return str(d)
        cid, err = admin_link.enqueue("con_web_open", {"rows": num("rows", 30, 5, 200), "cols": num("cols", 100, 20, 400)},
                                      request.form.get("pin", ""), request.form.get("code", ""))
        if err:
            _flash("⚠️ " + err)
        else:
            A._audit("admin_op", "con_web_open", "ターミナルを開くよう Mac に頼みました")
        return redirect(f"{BASE}/term" + (f"?cmd={cid}" if cid else ""))
    if action == "op":
        op = request.form.get("op", "")
        args = {k[4:]: v for k, v in request.form.items() if k.startswith("arg_")}
        cid, err = admin_link.enqueue(op, args, request.form.get("pin", ""), request.form.get("code", ""))
        if err:
            _flash("⚠️ " + err)
            return redirect(f"{BASE}?tab=ops")
        A._audit("admin_op", op, "操作を Mac に頼みました（新しい管理画面）")
        return redirect(f"{BASE}?tab=log&cmd={cid}")
    if action in ("tfa_begin", "tfa_confirm") and admin_2fa.enabled():
        _flash("2段階認証はすでに有効です。作り直すときは、いちど無効にしてください。")
    elif action in ("tfa_confirm", "tfa_disable") and A._too_many_fails("tfa:" + ip):
        _flash("失敗が続いたので、10分ほど待ってください。")
    elif action == "tfa_begin":
        try:
            admin_2fa.begin()
            _flash("認証アプリに鍵を登録して、表示された6桁を入れてください。")
        except Exception as exc:  # noqa: BLE001
            _flash("2段階認証を始められませんでした：" + str(getattr(exc, "message", exc))[:200])
    elif action == "tfa_confirm":
        done = admin_2fa.confirm(request.form.get("code", ""))
        if not done:
            A._note_fail("tfa:" + ip)
        _flash("2段階認証を有効にしました。" if done else "6桁の番号が合いませんでした。認証アプリの今の番号を入れてください。")
    elif action == "tfa_cancel":
        admin_2fa.cancel()
        _flash("2段階認証の設定をやめました。")
    elif action == "tfa_disable":
        off = admin_2fa.disable(request.form.get("code", ""))
        if not off:
            A._note_fail("tfa:" + ip)
        _flash("2段階認証を無効にしました。" if off else "6桁の番号が合わないので、無効にできませんでした。")
    return redirect(f"{BASE}?tab=settings")


@bp.get(BASE + "/api/cmd/<cid>")
def cmd_status(cid: str):
    if not _A()._is_admin():
        return jsonify(error="管理者モードが必要です。"), 403
    c = admin_link.command(cid)
    if c is None:
        return jsonify(error="見つかりません。"), 404
    return jsonify(c)


@bp.get(BASE + "/sales.csv")
def sales_csv():
    if not _A()._is_admin():
        return "管理者モードが必要です。", 403
    s = admin_link.sales_view()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日時", "注文番号", "部門", "内容", "金額", "支払い方法", "送金者", "状態"])
    for o in s["orders"]:
        w.writerow([_when(o.get("at")), o.get("order"), o.get("shop"), o.get("summary"), o.get("amount"),
                    o.get("method"), o.get("sender"), o.get("state_ja") or o.get("state")])
    w.writerow([])
    w.writerow(["日付", "売上", "件数", "無料"])
    for d in s["days"]:
        w.writerow([d["day"], d["yen"], d["paid"], d["free"]])
    name = "uriage_" + datetime.datetime.now(JST).strftime("%Y%m%d") + ".csv"
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}", "Cache-Control": "no-store"})


# ---------------------------------------------------------------- 🖥 ターミナル（term_link.py・static/term.js）
def _term_guard():
    """管理者のログイン＋合言葉（CSRF。ヘッダー X-CSRF）。だめならエラーの応答。"""
    if not _A()._is_admin():
        return jsonify(error="管理者モードが必要です。"), 403
    if request.method == "POST" and not hmac.compare_digest(request.headers.get("X-CSRF", "").encode(), _csrf().encode()):
        return jsonify(error="不正なリクエストです。"), 403
    return None


@bp.get(BASE + "/term")
def term_page():
    if not _A()._is_admin():
        return redirect(BASE)
    msg = session.pop("admin2_flash", "")
    cid = request.args.get("cmd", "")
    return render_template("admin_term.html", csrf=_csrf(), base=BASE, shop=site_config.SHOP_NAME, msg=msg,
                           mac=admin_link.mac_state(), term=term_link.status(), cmd=admin_link.command(cid) if cid else None)


@bp.get(BASE + "/api/term")
def term_poll():
    bad = _term_guard()
    if bad:
        return bad
    try:
        since = int(request.args.get("since", "0"))
    except ValueError:
        since = 0
    r = term_link.browser_poll(since)
    resp = jsonify(r)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post(BASE + "/api/term/in")
def term_in():
    bad = _term_guard()
    if bad:
        return bad
    data = (request.get_json(silent=True) or {}).get("data", "")
    if not isinstance(data, str):
        return jsonify(ok=False), 400
    return jsonify(ok=term_link.browser_input(data.encode("utf-8")))


@bp.post(BASE + "/api/term/resize")
def term_resize():
    bad = _term_guard()
    if bad:
        return bad
    j = request.get_json(silent=True) or {}
    try:
        term_link.browser_resize(int(j.get("rows")), int(j.get("cols")))
    except (TypeError, ValueError):
        return jsonify(ok=False), 400
    return jsonify(ok=True)


@bp.post(BASE + "/api/term/close")
def term_close():
    bad = _term_guard()
    if bad:
        return bad
    term_link.browser_close()
    _A()._audit("admin_op", "con_web_close", "ターミナルを閉じました")
    return jsonify(ok=True)
