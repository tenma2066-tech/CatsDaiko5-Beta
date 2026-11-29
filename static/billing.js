"use strict";
/* 請求リンク方式のお客さん側UI（共有）。各ページの支払いパネル(#payPanel)に「請求リンクで払う」を追加する。
   実際の確認(/pay)は各ページの payNow(null, 取引番号) に委譲するので、成功・保留・エラー表示はそのまま再利用される。
   data-billing="1" のときだけ動く。CSP の都合でインラインの onclick は使わず addEventListener で配線する。 */
(function () {
  var tag = document.currentScript;
  var ON = !!(tag && tag.getAttribute("data-billing") === "1");
  var ctx = { order: null, amount: 0, onConfirm: null };
  var els = null;

  function yen(n) { return Number(n || 0).toLocaleString("ja-JP") + "円"; }

  function build() {
    var panel = document.getElementById("payPanel");
    if (!panel) return null;
    var anchor = document.getElementById("payLinkField");
    var host = (anchor && anchor.parentNode) || panel.querySelector(".inner") || panel;
    var wrap = document.createElement("div");
    wrap.id = "billWrap";
    wrap.hidden = true;
    wrap.style.cssText = "margin-top:10px;padding-top:10px;border-top:1px solid rgba(128,128,128,.3)";
    wrap.innerHTML =
      '<button type="button" id="billStart" style="width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:2px solid #0a84ff;background:#0a84ff;color:#fff;font-weight:800;font-size:15px">または、請求リンクで払う</button>' +
      '<div id="billArea" hidden style="margin-top:10px">' +
        '<p style="font-size:13px;margin:0 0 6px">下のリンクをPayPayで開いて<b id="billYen">0円</b>を支払い、PayPayの取引詳細に出る「取引番号（注文ID）」を下に入れて確認してください。</p>' +
        '<input id="billLink" readonly style="width:100%;box-sizing:border-box;padding:10px;font-size:14px;border:2px solid rgba(128,128,128,.4);border-radius:10px;background:#fff;color:#111">' +
        '<div style="display:flex;gap:8px;margin:8px 0;flex-wrap:wrap">' +
          '<button type="button" id="billCopy" style="flex:1;min-width:110px;padding:10px;border-radius:10px;border:2px solid #0a84ff;background:#fff;color:#0a84ff;font-weight:700">リンクをコピー</button>' +
          '<a id="billOpen" target="_blank" rel="noopener" style="flex:1;min-width:110px;box-sizing:border-box;padding:10px;border-radius:10px;border:2px solid rgba(128,128,128,.4);text-align:center;text-decoration:none;color:inherit;font-weight:700">PayPayで開く</a>' +
        '</div>' +
        '<label for="billNo" style="display:block;font-size:13px;font-weight:700;margin-top:6px">払ったあとの取引番号（注文ID）</label>' +
        '<input id="billNo" autocomplete="off" spellcheck="false" placeholder="PayPayの取引詳細に出る番号" style="width:100%;box-sizing:border-box;padding:10px;font-size:15px;border:2px solid rgba(128,128,128,.4);border-radius:10px">' +
        '<p id="billErr" style="color:#d00;font-size:13px;min-height:1.2em;margin:6px 0"></p>' +
        '<button type="button" id="billGo" style="width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:2px solid #16a34a;background:#16a34a;color:#fff;font-weight:800;font-size:15px">払いました（確認する）</button>' +
      '</div>';
    host.appendChild(wrap);
    return {
      wrap: wrap,
      start: wrap.querySelector("#billStart"),
      area: wrap.querySelector("#billArea"),
      link: wrap.querySelector("#billLink"),
      copy: wrap.querySelector("#billCopy"),
      open: wrap.querySelector("#billOpen"),
      no: wrap.querySelector("#billNo"),
      err: wrap.querySelector("#billErr"),
      go: wrap.querySelector("#billGo"),
      yen: wrap.querySelector("#billYen")
    };
  }

  function post(url) {
    return fetch(url, { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" });
  }

  function reset() {
    if (!els) return;
    els.area.hidden = true;
    els.start.hidden = false;
    els.start.disabled = false;
    els.start.textContent = "または、請求リンクで払う";
    els.link.value = "";
    els.no.value = "";
    els.err.textContent = "";
  }

  function wire() {
    els.link.addEventListener("click", function () { els.link.select(); });
    els.start.addEventListener("click", async function () {
      els.start.disabled = true;
      els.start.textContent = "請求リンクを作成中…";
      els.err.textContent = "";
      try {
        var r = await post("/api/orders/" + ctx.order + "/billing");
        var j = await r.json();
        if (!r.ok || !j.link) {
          els.err.textContent = (j && j.error) || "請求リンクを作れませんでした。";
          els.start.disabled = false;
          els.start.textContent = "または、請求リンクで払う";
          return;
        }
        els.link.value = j.link;
        els.open.href = j.link;
        els.yen.textContent = yen(ctx.amount);
        els.start.hidden = true;
        els.area.hidden = false;
      } catch (e) {
        els.err.textContent = "通信エラーです。もう一度お試しください。";
        els.start.disabled = false;
        els.start.textContent = "または、請求リンクで払う";
      }
    });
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
    open: function (order, amount, fresh, onConfirm) {
      if (!ON || !els) return;
      ctx.order = order; ctx.amount = amount; ctx.onConfirm = onConfirm;
      reset();
      els.wrap.hidden = !fresh;   // 新規の支払いのときだけ出す（保留の再確認・支払い済みでは出さない）
    },
    close: function () { if (els) { els.wrap.hidden = true; reset(); } }
  };

  function init() { if (!ON) return; els = build(); if (els) wire(); }
  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", init); } else { init(); }
})();
