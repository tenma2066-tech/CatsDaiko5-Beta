/* 「保留の解除のしかた」（にゃんこ・ツムツム・ぷにぷにの支払い画面で共通）。
   支払いが PayPay 側で保留になったとき、支払い画面の中に出す。
   HoldGuide.show(after) … after（要素）のすぐ下に出す／HoldGuide.hide() … 消す */
(function () {
  "use strict";
  var ID = "holdGuide";
  function el(tag, text, css) { var e = document.createElement(tag); if (text) e.textContent = text; if (css) e.style.cssText = css; return e; }
  function build() {
    var box = el("details", "", "margin:10px 0 4px;padding:10px 12px;border:2px solid #2f7df6;border-radius:12px;background:rgba(47,125,246,.08);text-align:left;font-size:14px;line-height:1.7");
    box.id = ID; box.open = true;
    var sum = el("summary", "🔓 保留の解除のしかた（送金した方のPayPayアプリで）", "cursor:pointer;font-weight:800;font-size:15px");
    var why = el("p", "保留は PayPay の安全確認です。お金はまだお店に届いていません。送金した方が PayPay アプリで「自分の送金です」と確かめると、先へ進みます。", "margin:8px 0 6px");
    var ol = el("ol", "", "margin:0 0 6px;padding-left:1.4em");
    ["送金リンクを作った方のスマホで、PayPay アプリを開きます。",
     "PayPay から届いた通知（お知らせ）か、アプリの「取引履歴」から、この送金を開きます。",
     "画面の案内に沿って、この送金を確認（承認）して、保留を解除します。",
     "解除できたら、この画面では何もしなくて大丈夫です。自動で確かめて実行します（すぐ進めたいときは「今すぐ確認する」）。"
    ].forEach(function (t) { ol.append(el("li", t, "margin:2px 0")); });
    var warn = el("ul", "", "margin:4px 0 0;padding-left:1.2em;font-size:13px");
    ["同じリンクを貼り直したり、新しく送金し直したりしないでください（二重払いになります）。",
     "送金を「取り消す」と、このご注文は進みません。",
     "この画面は閉じても大丈夫です。サーバーが7日間、自動で確認を続けます。",
     "解除の画面が見つからないときは、PayPay アプリのヘルプで「保留」と調べるか、注文番号を添えてお店にお問い合わせください。"
    ].forEach(function (t) { warn.append(el("li", t, "margin:2px 0")); });
    var note = el("p", "※ アプリの版によって、ボタンや画面の名前が少し違うことがあります。", "margin:6px 0 0;font-size:12px;opacity:.75");
    box.append(sum, why, ol, warn, note);
    return box;
  }
  window.HoldGuide = {
    show: function (after) {
      var old = document.getElementById(ID);
      if (old) return old;
      if (!after || !after.parentNode) return null;
      var g = build(); after.parentNode.insertBefore(g, after.nextSibling); return g;
    },
    hide: function () { var g = document.getElementById(ID); if (g) g.remove(); }
  };
})();
