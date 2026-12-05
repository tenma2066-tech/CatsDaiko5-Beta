"""🤝 取引ページ（deals.py）の画面。

- 管理（自分）：/admin/deals … 取引を作る・一覧・相手リンクの表示・「払った→コード表示」・取り消し。管理者ログインが要る。
- 相手（公開・鍵つき）：/deal/<id>?k=<鍵> … 価格・受け取り先 PayPay・納品コードを入れる（1回だけ）。鍵が合うときだけ。
- お金は動かさない（入金は相手の PayPay へ自分が直接。ここは入れ物と手順だけ）。
"""
from __future__ import annotations

import datetime
import hmac

from flask import Blueprint, Response, redirect, render_template_string, request, session
from zoneinfo import ZoneInfo

import deals
import site_config

bp = Blueprint("deals_web", __name__)
BASE = "/admin"
JST = ZoneInfo("Asia/Tokyo")


def _A():
    import app
    return app


def _csrf() -> str:
    import secrets
    return session.setdefault("admin_csrf", secrets.token_urlsafe(32))


def _csrf_ok() -> bool:
    return hmac.compare_digest(request.form.get("csrf", "").encode(), _csrf().encode())


def _when(ts) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts), JST).strftime("%m/%d %H:%M") if ts else "—"
    except (TypeError, ValueError, OSError):
        return "—"


def _link(did: str, key: str) -> str:
    return request.url_root.rstrip("/") + "/deal/" + did + "?k=" + key


# ---------------------------------------------------------------- 管理（自分）
@bp.get(BASE + "/deals")
def deals_home():
    if not _A()._is_admin():
        return redirect(BASE)
    # コードや相手の鍵は Cookie（セッション）に入れない（署名だけで暗号化されず、長いと捨てられるため・2026-12-06 レビュー）。
    # Cookie には取引の ID だけを入れ、中身はここでサーバーの保存から読む。
    new = revealed = None
    nid = session.pop("deal_new", None)
    if isinstance(nid, str) and deals.key_of(nid):
        new = {"id": nid, "link": _link(nid, deals.key_of(nid))}
    sid = request.args.get("show", "")
    if sid:
        r = deals.revealed(sid)
        if r:
            revealed = {"id": sid, "code": r["code"], "price": r["price"]}
    resp = Response(render_template_string(ADMIN_HTML, base=BASE, shop=site_config.SHOP_NAME, csrf=_csrf(),
                                           rows=deals.listing(), when=_when, msg=session.pop("deal_msg", ""),
                                           new=new, revealed=revealed))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post(BASE + "/deals/new")
def deals_new():
    if not _A()._is_admin() or not _csrf_ok():
        return redirect(BASE + "/deals")
    d = deals.create(note=request.form.get("note", ""))
    session["deal_new"] = d["id"]
    return redirect(BASE + "/deals")


@bp.post(BASE + "/deals/<did>/paid")
def deals_paid(did):
    if not _A()._is_admin() or not _csrf_ok():
        return redirect(BASE + "/deals")
    try:
        deals.mark_paid(did)
    except ValueError as exc:
        session["deal_msg"] = "⚠️ " + str(exc)
        return redirect(BASE + "/deals")
    return redirect(BASE + "/deals?show=" + did)


@bp.post(BASE + "/deals/<did>/void")
def deals_void(did):
    if not _A()._is_admin() or not _csrf_ok():
        return redirect(BASE + "/deals")
    session["deal_msg"] = "取り消しました。" if deals.void(did) else "⚠️ 取り消せませんでした（受け取り済みなどの可能性）。"
    return redirect(BASE + "/deals")


# ---------------------------------------------------------------- 相手（公開・鍵つき）
@bp.route("/deal/<did>", methods=["GET", "POST"])
def deal_seller(did):
    A = _A()
    ip = A._client_ip()
    if not A._rate_ok("deal:" + ip, 30, 600):   # 総当たり対策：同じIPから10分に30回まで（鍵は128bitで推測不能だが念のため）
        return render_template_string(SELLER_HTML, shop=site_config.SHOP_NAME, bad=True, v=None, did=did, key="",
                                      msg=""), 429
    key = request.values.get("k", "")
    v = deals.seller_view(did, key)
    if not v:
        return render_template_string(SELLER_HTML, shop=site_config.SHOP_NAME, bad=True, v=None, did=did, key=key, msg=""), 404
    msg = ""
    if request.method == "POST" and v["state"] == "open":
        try:
            v = deals.seller_submit(did, key, int(request.form.get("price", "0") or 0),
                                    request.form.get("pay_to", ""), request.form.get("code", ""))
            msg = "done"
        except (ValueError, TypeError) as exc:
            msg = str(exc) or "入力を確認してください。"
    return render_template_string(SELLER_HTML, shop=site_config.SHOP_NAME, bad=False, v=v, did=did, key=key, msg=msg)


ADMIN_HTML = """<!doctype html><html lang=ja><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><meta name=robots content="noindex">
<title>取引｜{{ shop }}</title><style>
body{font:15px/1.6 -apple-system,"Hiragino Sans",sans-serif;margin:0;background:#f6f8fa;color:#1f2328}
header{background:#24292f;color:#fff;padding:10px 14px;display:flex;justify-content:space-between}
header a{color:#fff}.wrap{max-width:820px;margin:0 auto;padding:12px}
.card{background:#fff;border:1px solid #d1d9e0;border-radius:10px;padding:12px 14px;margin-bottom:10px}
input,textarea{width:100%;font:inherit;padding:8px;border:1px solid #d1d9e0;border-radius:8px;box-sizing:border-box}
.btn{font:inherit;padding:8px 14px;border-radius:8px;border:1px solid #d1d9e0;background:#fff;cursor:pointer}
.btn.pri{background:#1f6feb;color:#fff;border-color:#1f6feb}.btn.ng{background:#cf222e;color:#fff;border-color:#cf222e}
.sub{color:#59636e;font-size:13px}.ok{color:#1a7f37}.warn{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:8px 10px}
.tag{display:inline-block;padding:2px 8px;border-radius:999px;font-size:13px;font-weight:600}
.t-open{background:#eef1f5;color:#59636e}.t-ready{background:#fff4d6;color:#9a6700}.t-done{background:#dcfce7;color:#1a7f37}.t-void{background:#ffe4e4;color:#cf222e}
code{background:#eef;padding:2px 6px;border-radius:5px;word-break:break-all}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
</style></head><body>
<header><b>🤝 取引</b><a href="{{ base }}">← 管理画面</a></header><div class=wrap>
{% if msg %}<div class="card warn">{{ msg }}</div>{% endif %}
{% if new %}<div class="card"><b>相手に渡すリンクができました（1回限り・このリンクを相手に送ってください）</b>
<p><code>{{ new.link }}</code></p><div class=sub>相手がこのリンクで「価格・受け取り先PayPay・コード」を入れます。</div></div>{% endif %}
{% if revealed %}<div class="card"><b class=ok>✅ コードを受け取りました（{{ revealed.price }}円の取引）</b>
<p><code>{{ revealed.code }}</code></p><div class=sub>※ この表示はこの画面を離れると消えます。控えてください。</div></div>{% endif %}
<div class=card><b>新しい取引を作る</b>
<form method=post action="{{ base }}/deals/new"><input type=hidden name=csrf value="{{ csrf }}">
<label class=sub>メモ（任意・相手や内容の覚え書き）</label><input name=note maxlength=200 placeholder="例：〇〇さんからアカウント購入">
<p><button class="btn pri">作る → 相手リンクを出す</button></p></form></div>
<div class=card><b>取引の一覧</b>
{% for r in rows %}<div style="border-top:1px solid #eee;padding:8px 0">
<div class=row><span class="tag t-{{ r.state }}">{{ r.state_ja }}</span><span class=sub>{{ when(r.created) }}</span>
{% if r.price %}<span>・{{ "{:,}".format(r.price) }}円</span>{% endif %}
{% if r.note %}<span class=sub>・{{ r.note }}</span>{% endif %}</div>
{% if r.pay_to %}<div class=sub>相手の受け取り先：{{ r.pay_to }}</div>{% endif %}
<form method=post action="{{ base }}/deals/{{ r.id }}/paid" class=row style="margin-top:6px">
<input type=hidden name=csrf value="{{ csrf }}">
{% if r.state == 'ready' %}<button class="btn pri" onclick="return confirm('相手に {{ "{:,}".format(r.price) }}円 を払いましたか？\n払っていないのに押すと、払った扱いになります。')">✅ 相手に払った → コードを受け取る</button>{% endif %}
{% if r.state == 'done' %}<button class="btn">🔑 コードをもう一度見る</button>{% endif %}
</form>
{% if r.state in ('open','ready') %}<form method=post action="{{ base }}/deals/{{ r.id }}/void" style="margin-top:4px">
<input type=hidden name=csrf value="{{ csrf }}"><button class="btn ng" onclick="return confirm('取り消しますか？')">取り消す</button></form>{% endif %}
</div>{% else %}<div class=sub>まだ取引はありません。</div>{% endfor %}</div>
<div class=sub>※ お金は動かしません。入金は相手の PayPay へ、あなたが PayPay アプリ等で直接払ってください。「払った」を押すとコードが出ます。</div>
</div></body></html>"""

SELLER_HTML = """<!doctype html><html lang=ja><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><meta name=robots content="noindex">
<title>取引｜{{ shop }}</title><style>
body{font:15px/1.7 -apple-system,"Hiragino Sans",sans-serif;margin:0;background:#f6f8fa;color:#1f2328}
.wrap{max-width:560px;margin:0 auto;padding:16px}.card{background:#fff;border:1px solid #d1d9e0;border-radius:12px;padding:16px;margin-top:12px}
input,textarea{width:100%;font:inherit;padding:10px;border:1px solid #d1d9e0;border-radius:8px;box-sizing:border-box}
label{display:block;font-size:13px;color:#59636e;margin-top:10px}
.btn{font:inherit;padding:10px 16px;border-radius:8px;border:0;background:#1f6feb;color:#fff;width:100%;margin-top:14px;cursor:pointer}
.ok{color:#1a7f37}.warn{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:8px 10px}.sub{color:#59636e;font-size:13px}
</style></head><body><div class=wrap>
<h2>🤝 取引（{{ shop }}）</h2>
{% if bad %}<div class="card warn">このリンクは使えません。取り消されたか、期限切れの可能性があります。相手にリンクを作り直してもらってください。</div>
{% elif v.state == 'open' and msg != 'done' %}
{% if msg %}<div class="card warn">⚠️ {{ msg }}</div>{% endif %}
<div class=card><div class=sub>価格・あなたの受け取り先 PayPay・渡すコードを入れてください（送信は1回だけ）。相手がこの価格をあなたの PayPay に払ったあと、相手にコードが表示されます。</div>
<form method=post>
<label>価格（円）</label><input name=price inputmode=numeric required placeholder="例：1500">
<label>受け取り先の PayPay（請求リンク・PayPay ID など・任意）</label><input name=pay_to maxlength=300 placeholder="https://qr.paypay.ne.jp/… など">
<label>渡すコード／内容（相手が支払ったら表示されます）</label><textarea name=code rows=5 required placeholder="アカウント情報・引き継ぎコードなど"></textarea>
<button class=btn>この内容で送る</button></form></div>
{% elif msg == 'done' or v.state in ('ready','done') %}
<div class="card"><b class=ok>✅ 送信しました</b><div class=sub>相手（{{ "{:,}".format(v.price) }}円）の支払いを待っています。支払いが済むと、相手にコードが表示されます。この画面は閉じて大丈夫です。</div></div>
{% else %}<div class="card warn">この取引は進行中、または終了しています。</div>{% endif %}
<div class=sub style=margin-top:14px>※ お金のやり取りは PayPay で直接行われます。コードは支払い後に相手へ渡されます。</div>
</div></body></html>"""
