"use strict";
/* 請求リンク方式のお客さん側UI（共有）。data-billing="1"（＝管理でオン＋PayPay可＋モバイル接続）のときだけ動く。
   オンのときは、新規の支払い画面から「元の送金リンク貼り付け」を隠し、請求リンク方式だけにする。
   実際の確認(/pay)は各ページの payNow(null, 取引番号) に委譲するので、成功・保留・エラー表示は再利用される。
   見た目はお店のテーマ変数（--ink/--soft/--line/--accent/--muted/--panel/--bad）に揃える（4ページ共通・ダーク対応）。
   CSP の都合でインラインの onclick は使わず addEventListener で配線する。 */
(function () {
  var tag = document.currentScript;
  var ON = !!(tag && tag.getAttribute("data-billing") === "1");
  var ctx = { order: null, amount: 0, onConfirm: null, link: "", linkOrder: null };
  var els = null;

  function yen(n) { return Number(n || 0).toLocaleString("ja-JP") + "円"; }
  function byId(id) { return document.getElementById(id); }

  /* オン時に隠す「元の支払いUI」。隠す前の hidden を覚えておき、請求式を閉じたら戻す。 */
  var HIDE_IDS = ["payLinkField", "paySteps", "payInfo", "payGo"];
  var saved = {};
  function hideOriginal() {
    HIDE_IDS.forEach(function (id) { var e = byId(id); if (e) { saved[id] = e.hidden; e.hidden = true; } });
  }
  function restoreOriginal() {
    HIDE_IDS.forEach(function (id) { var e = byId(id); if (e && id in saved) { e.hidden = saved[id]; } });
    saved = {};
  }

  /* お店のテーマ変数を使ったスコープCSS（#billWrap 配下だけ）。クラス名に依存せず、全ページで同じ見た目になる。 */
  function injectStyle() {
    if (byId("billStyle")) return;
    var css =
      "#billWrap{margin-top:8px}" +
      "#billWrap .bnote{margin:0 0 10px;padding:10px 12px;border:2px solid var(--line,#17181c);border-radius:12px;background:var(--soft,#f1f4f8);font-size:13.5px;line-height:1.6;color:var(--ink,#17181c)}" +
      "#billWrap .bnote b{color:var(--ink,#17181c)}" +
      "#billWrap .bhead{display:block;font-weight:800;font-size:14px;margin-bottom:3px}" +
      "#billWrap .bsteps{margin:10px 0;padding:10px 12px 10px 30px;border-radius:12px;background:var(--soft,#f1f4f8);font-size:13.5px;line-height:1.8;color:var(--ink,#17181c)}" +
      "#billWrap .bsteps li{margin:1px 0}" +
      "#billWrap .blabel{display:block;font-size:13px;font-weight:700;color:var(--muted,#5b6472);margin:12px 0 4px}" +
      "#billWrap .binput{width:100%;box-sizing:border-box;padding:11px 12px;font-size:15px;border:2px solid var(--line,#17181c);border-radius:10px;background:var(--panel,#fff);color:var(--ink,#17181c)}" +
      "#billWrap .binput[readonly]{font-size:13.5px;color:var(--muted,#5b6472)}" +
      "#billWrap .brow{display:flex;gap:8px;margin:8px 0;flex-wrap:wrap}" +
      "#billWrap .bbtn{min-height:44px;padding:11px 12px;border:2px solid var(--line,#17181c);border-radius:10px;background:var(--panel,#fff);color:var(--ink,#17181c);font-size:15px;font-weight:700;cursor:pointer;box-shadow:0 2px 0 var(--line,#17181c);text-align:center;text-decoration:none;display:inline-flex;align-items:center;justify-content:center}" +
      "#billWrap .bbtn:active{transform:translateY(1px);box-shadow:0 1px 0 var(--line,#17181c)}" +
      "#billWrap .bbtn.bopen{flex:2;min-width:150px;background:#ff0033;border-color:#ff0033;color:#fff}" +
      "#billWrap .bbtn.bcopy{flex:1;min-width:110px}" +
      "#billWrap .bbtn.bgo{width:100%;margin-top:12px;background:var(--accent,#ffc42e);border-color:var(--line,#17181c);color:#17181c;font-weight:800}" +
      "#billWrap .bbtn.bretry{width:100%;margin-top:8px}" +
      "#billWrap .bsub{font-size:12.5px;color:var(--muted,#5b6472);margin:6px 0 0;line-height:1.6}" +
      "#billWrap .berr{margin:8px 0 0;padding:10px 12px;border:2px solid var(--bad,#d93636);border-radius:10px;font-size:13.5px;line-height:1.5;color:var(--ink,#17181c)}" +
      "#billWrap .berr b{display:block;color:var(--bad,#d93636)}" +
      "#billWrap .bloading{font-size:13px;color:var(--muted,#5b6472);padding:6px 0}";
    var st = document.createElement("style");
    st.id = "billStyle";
    st.textContent = css;
    document.head.appendChild(st);
  }

  function build() {
    var panel = byId("payPanel");
    if (!panel) return null;
    injectStyle();
    var anchor = byId("payLinkField");
    var host = (anchor && anchor.parentNode) || panel.querySelector(".inner") || panel;
    var wrap = document.createElement("div");
    wrap.id = "billWrap";
    wrap.hidden = true;
    wrap.innerHTML =
      '<div class="bnote"><span class="bhead">💳 お支払い方法が新しくなりました</span>' +
        'PayPayの<b>請求リンク</b>でお支払いください。お店が発行するリンクに <b class="byen">0円</b> を払って、' +
        '最後に<b>「取引番号」</b>を入れると、<b>自動で入金を確認</b>して処理を始めます。</div>' +
      '<div class="bloading" id="billLoading">請求リンクを準備しています…</div>' +
      '<div id="billArea" hidden>' +
        '<ol class="bsteps">' +
          '<li>下の<b>「PayPayで開いて払う」</b>を押す（またはリンクをコピーしてPayPayで開く）</li>' +
          '<li><b class="byen">0円</b>を支払う（金額はそのままでOK）</li>' +
          '<li>支払い後、PayPayの<b>取引詳細</b>に出る<b>「取引番号」</b>をコピー</li>' +
          '<li>その番号を下に貼り付けて<b>「払いました」</b>を押す</li>' +
        '</ol>' +
        '<span class="blabel">請求リンク</span>' +
        '<input id="billLink" class="binput" readonly>' +
        '<div class="brow">' +
          '<a id="billOpen" class="bbtn bopen" target="_blank" rel="noopener">PayPayで開いて払う</a>' +
          '<button type="button" id="billCopy" class="bbtn bcopy">リンクをコピー</button>' +
        '</div>' +
        '<span class="blabel">払ったあとの取引番号</span>' +
        '<input id="billNo" class="binput" autocomplete="off" spellcheck="false" inputmode="latin" placeholder="PayPayの取引詳細に出る番号">' +
        '<p class="bsub">取引番号の見つけ方：PayPayアプリ →「残高」または「取引履歴」→ この支払いをタップ → 画面に出る<b>取引番号（英数字）</b>。</p>' +
        '<div id="billErr" class="berr" role="alert" hidden><b>確認できませんでした</b><span id="billErrMsg"></span></div>' +
        '<button type="button" id="billGo" class="bbtn bgo">払いました（確認する）</button>' +
      '</div>' +
      '<div id="billFail" hidden>' +
        '<div class="berr"><b>請求リンクを作れませんでした</b><span id="billFailMsg"></span></div>' +
        '<button type="button" id="billRetry" class="bbtn bretry">もう一度、請求リンクを作る</button>' +
      '</div>';
    host.appendChild(wrap);
    return {
      wrap: wrap, loading: wrap.querySelector("#billLoading"), area: wrap.querySelector("#billArea"),
      link: wrap.querySelector("#billLink"), copy: wrap.querySelector("#billCopy"), open: wrap.querySelector("#billOpen"),
      no: wrap.querySelector("#billNo"), err: wrap.querySelector("#billErr"), errMsg: wrap.querySelector("#billErrMsg"),
      go: wrap.querySelector("#billGo"), yens: wrap.querySelectorAll(".byen"),
      fail: wrap.querySelector("#billFail"), failMsg: wrap.querySelector("#billFailMsg"), retry: wrap.querySelector("#billRetry")
    };
  }

  function post(url) {
    return fetch(url, { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" });
  }

  function setYen() {
    var t = yen(ctx.amount);
    for (var i = 0; i < els.yens.length; i++) els.yens[i].textContent = t;
  }

  function showLink(link) {
    ctx.link = link; ctx.linkOrder = ctx.order;
    els.link.value = link; els.open.href = link; setYen();
    els.loading.hidden = true; els.fail.hidden = true; els.area.hidden = false;
  }

  async function fetchLink() {
    if (ctx.link && ctx.linkOrder === ctx.order) { showLink(ctx.link); return; }   /* 同じ注文は作り直さない */
    els.area.hidden = true; els.fail.hidden = true; els.loading.hidden = false; els.err.hidden = true;
    try {
      var r = await post("/api/orders/" + ctx.order + "/billing");
      var j = await r.json();
      if (!r.ok || !j.link) {
        els.loading.hidden = true; els.fail.hidden = false;
        els.failMsg.textContent = (j && j.error) || "請求リンクを作れませんでした。少し待ってからお試しください。";
        return;
      }
      showLink(j.link);
    } catch (e) {
      els.loading.hidden = true; els.fail.hidden = false;
      els.failMsg.textContent = "通信エラーです。もう一度お試しください。";
    }
  }

  function wire() {
    els.link.addEventListener("click", function () { els.link.select(); });
    els.retry.addEventListener("click", fetchLink);
    els.copy.addEventListener("click", function () {
      var v = els.link.value;
      var done = function () { els.copy.textContent = "✅ コピーしました"; };
      var fallback = function () { els.link.select(); try { document.execCommand("copy"); } catch (e) {} done(); };
      if (navigator.clipboard) { navigator.clipboard.writeText(v).then(done).catch(fallback); } else { fallback(); }
    });
    els.go.addEventListener("click", function () {
      var no = els.no.value.trim();
      if (no.length < 6) {
        els.errMsg.textContent = "PayPayの取引番号を入れてください（取引詳細に出る英数字の番号です）。";
        els.err.hidden = false; els.no.focus(); return;
      }
      els.err.hidden = true;
      if (ctx.onConfirm) ctx.onConfirm(no);
    });
  }

  window.Billing = {
    enabled: ON,
    open: function (order, amount, fresh, onConfirm) {
      if (!ON || !els) return;
      ctx.order = order; ctx.amount = amount; ctx.onConfirm = onConfirm;
      els.copy.textContent = "リンクをコピー";
      els.no.value = ""; els.err.hidden = true;
      if (fresh) {
        hideOriginal();              /* 新規の支払いでは、元の送金リンク貼り付けを消して請求式だけにする */
        els.wrap.hidden = false;
        fetchLink();
      } else {
        els.wrap.hidden = true;      /* 保留の再確認・支払い済みでは、元の流れ（確認/開始ボタン）を使う */
        saved = {};                  /* 元UIは各ページの openPay が設定済み。保存は破棄（戻し過ぎない） */
      }
    },
    close: function () { if (els) { els.wrap.hidden = true; restoreOriginal(); } }
  };

  function init() { if (!ON) return; els = build(); if (els) wire(); }
  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", init); } else { init(); }
})();
