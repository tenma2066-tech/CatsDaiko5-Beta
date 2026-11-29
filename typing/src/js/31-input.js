/* ==========================================================================
 * Input — 入力の一元管理
 *  物理キーボード / 端末の仮想キーボード / 画面上キーボード / かな(フリック)入力
 *  IMEオン検知・キーリピート無視・修飾キー除外・フォーカス喪失時の一時停止
 * ========================================================================== */
const Input = (() => {
  'use strict';
  let field = null, handler = null, imeWarnAt = 0;
  const PRINT = /^[ -~]$/;

  function init() {
    field = document.getElementById('typer');
    document.addEventListener('keydown', onKeyDown, true);
    field.addEventListener('input', onInput);
    field.addEventListener('compositionend', onCompEnd);
    window.addEventListener('blur', () => handler && handler.pause && handler.pause('blur'));
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) { if (handler && handler.pause) handler.pause('hidden'); Sound.suspend(); }
      else Sound.resume();
    });
    if (window.visualViewport) {
      const vv = () => document.documentElement.style.setProperty('--vvh', window.visualViewport.height + 'px');
      window.visualViewport.addEventListener('resize', vv); vv();
    }
    // 入力欄がフォーカスを失っても、画面をタップすれば戻る
    document.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'touch' && !App.touchSeen) { App.touchSeen = true; if (handler && handler.kbd) { handler.kbd.setTappable(useOwnKeyboard()); handler.kbd.el.hidden = false; configureField(); } }
      if (!handler) return;
      if (e.target.closest('button, input, select, a, .modal')) return;
      focus();
    });
  }

  function attach(h) { handler = h; configureField(); focus(); }
  function detach(h) { if (!h || handler === h) { handler = null; if (field) field.blur(); } }
  function configureField() {
    if (!field) return;
    const kana = App.settings.kanaInput;
    // 画面上キーボードを使う時は端末のキーボードを出さない
    field.setAttribute('inputmode', kana ? 'text' : (useOwnKeyboard() ? 'none' : 'url'));
    field.setAttribute('lang', kana ? 'ja' : 'en');
  }
  function focus() { if (field && handler) { try { field.focus({ preventScroll: true }); } catch (_) { field.focus(); } } }
  function touchDevice() { return !!App.touchSeen || ((navigator.maxTouchPoints || 0) > 0 && typeof matchMedia !== 'undefined' && matchMedia('(pointer: coarse)').matches); }
  function useOwnKeyboard() {
    const v = App.settings.vkbd;
    if (v === 'on') return true;
    if (v === 'off') return false;
    return touchDevice() && !App.hasPhysicalKeys && !App.settings.kanaInput;
  }

  function imeWarn() {
    const t = Date.now();
    if (t - imeWarnAt < 4000) return;
    imeWarnAt = t;
    UI.toast('にほんご にゅうりょくが ON に なっているよ。「英数」や「半角/全角」キーで きりかえてね。', 'warn', 4500);
    if (handler && handler.ime) handler.ime();
  }

  function onKeyDown(e) {
    if (UI.modalOpen) {
      if (e.key === 'Escape') { e.preventDefault(); UI.closeModal(); }
      else UI.trapFocus(e);
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      if (handler && handler.pause) handler.pause('esc'); else UI.back();
      return;
    }
    if (!handler) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;            // ショートカットは邪魔しない
    if (e.isComposing || e.key === 'Process' || e.keyCode === 229) {
      if (!App.settings.kanaInput) imeWarn();
      return;
    }
    if (e.key === 'Enter') { if (handler.enter) { e.preventDefault(); handler.enter(); } return; }
    if (e.key === 'Tab') return;
    if (typeof e.key !== 'string' || e.key.length !== 1 || !PRINT.test(e.key)) return;
    if (App.settings.kanaInput && !/^[0-9a-z\-]$/i.test(e.key)) return;
    e.preventDefault();
    if (e.repeat) return;                                       // キーリピートは無視
    App.hasPhysicalKeys = true;
    if (App.settings.kanaInput) return; // かな入力モードではIMEからの確定文字のみ扱う
    handler.key(e.key, 'kbd');
  }
  function onInput(e) {
    if (!handler) { field.value = ''; return; }
    if (e.isComposing) return;
    const v = field.value; field.value = '';
    feedText(v, e.inputType);
  }
  function onCompEnd(e) {
    const v = e.data || field.value; field.value = '';
    if (!handler) return;
    feedText(v, 'composition');
  }
  function feedText(v, kind) {
    if (!v) return;
    for (const ch of v) {
      if (App.settings.kanaInput) { handler.kana(ch, 'touch'); continue; }
      if (PRINT.test(ch)) handler.key(ch, 'touch');
      else if (/[぀-ヿ]/.test(ch)) imeWarn();
    }
    if (kind === 'composition' && !App.settings.kanaInput) imeWarn();
  }
  /** 画面上キーボードからの入力 */
  function virtual(ch) { if (handler) handler.key(ch, 'touch'); }

  return { init, attach, detach, focus, virtual, useOwnKeyboard, touchDevice, configureField };
})();
