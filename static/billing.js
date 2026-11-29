"use strict";
/* 請求リンク方式のお客さん側UI（共有）。data-billing="1"（＝管理でオン＋PayPay可＋モバイル接続）のときだけ動く。
   オンのときは、新規の支払い画面から「元の送金リンク貼り付け」を隠し、請求リンク方式だけにする。
   実際の確認(/pay)は各ページの payNow(null, 取引番号) に委譲するので、成功・保留・エラー表示は再利用される。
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

  function build() {
    var panel = byId("payPanel");
    if (!panel) return null;
    var anchor = byId("payLinkField");
    var host = (anchor && anchor.parentNode) || panel.querySelector(".inner") || panel;
    var wrap = document.createElement("div");
    wrap.id = "billWrap";
    wrap.hidden = true;
    wrap.style.cssText = "margin-top:6px";
    wrap.innerHTML =
      '<p style="font-size:14px;font-weight:800;margin:0 0 6px">PayPayの請求リンクで支払い</p>' +
      '<div id="billLoading" style="font-size:13px;color:#666">請求リンクを準備しています…</div>' +
      '<div id="billArea" hidden>' +
        '<p style="font-size:13px;margin:0 0 6px">下のリンクをPayPayで開いて<b id="billYen">0円</b>を支払い、PayPayの取引詳細に出る「取引番号（注文ID）」を下に入れて確認してください。</p>' +
        '<input id="billLink" readonly style="width:100%;box-sizing:border-box;padding:10px;font-size:14px;border:2px solid rgba(128,128,128,.4);border-radius:10px;background:#fff;color:#111">' +
        '<div style="display:flex;gap:8px;margin:8px 0;flex-wrap:wrap">' +
          '<a id="billOpen" target="_blank" rel="noopener" style="flex:2;min-width:140px;box-sizing:border-box;padding:12px;border-radius:10px;border:2px solid #ff0033;background:#ff0033;color:#fff;text-align:center;text-decoration:none;font-weight:800">PayPayで開いて払う</a>' +
          '<button type="button" id="billCopy" style="flex:1;min-width:110px;padding:12px;border-radius:10px;border:2px solid #0a84ff;background:#fff;color:#0a84ff;font-weight:700">リンクをコピー</button>' +
        '</div>' +
        '<label for="billNo" style="display:block;font-size:13px;font-weight:700;margin-top:6px">払ったあとの取引番号（注文ID）</label>' +
        '<input id="billNo" autocomplete="off" spellcheck="false" placeholder="PayPayの取引詳細に出る番号" style="width:100%;box-sizing:border-box;padding:10px;font-size:15px;border:2px solid rgba(128,128,128,.4);border-radius:10px">' +
        '<p id="billErr" style="color:#d00;font-size:13px;min-height:1.2em;margin:6px 0"></p>' +
        '<button type="button" id="billGo" style="width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:2px solid #16a34a;background:#16a34a;color:#fff;font-weight:800;font-size:15px">払いました（確認する）</button>' +
      '</div>' +
      '<div id="billFail" hidden style="margin-top:6px"><p id="billFailMsg" style="color:#d00;font-size:13px;margin:0 0 6px"></p>' +
        '<button type="button" id="billRetry" style="width:100%;box-sizing:border-box;padding:10px;border-radius:10px;border:2px solid #0a84ff;background:#fff;color:#0a84ff;font-weight:700">もう一度、請求リンクを作る</button></div>';
    host.appendChild(wrap);
    return {
      wrap: wrap, loading: wrap.querySelector("#billLoading"), area: wrap.querySelector("#billArea"),
      link: wrap.querySelector("#billLink"), copy: wrap.querySelector("#billCopy"), open: wrap.querySelector("#billOpen"),
      no: wrap.querySelector("#billNo"), err: wrap.querySelector("#billErr"), go: wrap.querySelector("#billGo"),
      yen: wrap.querySelector("#billYen"), fail: wrap.querySelector("#billFail"), failMsg: wrap.querySelector("#billFailMsg"),
      retry: wrap.querySelector("#billRetry")
    };
  }

  function post(url) {
    return fetch(url, { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" });
  }

  function showLink(link) {
    ctx.link = link; ctx.linkOrder = ctx.order;
    els.link.value = link; els.open.href = link; els.yen.textContent = yen(ctx.amount);
    els.loading.hidden = true; els.fail.hidden = true; els.area.hidden = false;
  }

  async function fetchLink() {
    if (ctx.link && ctx.linkOrder === ctx.order) { showLink(ctx.link); return; }   /* 同じ注文は作り直さない */
    els.area.hidden = true; els.fail.hidden = true; els.loading.hidden = false; els.err.textContent = "";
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
      if (no.length < 6) { els.err.textContent = "PayPayの取引番号（注文ID）を入れてください。"; return; }
      els.err.textContent = "";
      if (ctx.onConfirm) ctx.onConfirm(no);
    });
  }

  window.Billing = {
    enabled: ON,
    open: function (order, amount, fresh, onConfirm) {
      if (!ON || !els) return;
      ctx.order = order; ctx.amount = amount; ctx.onConfirm = onConfirm;
      els.copy.textContent = "リンクをコピー";
      els.no.value = ""; els.err.textContent = "";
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
