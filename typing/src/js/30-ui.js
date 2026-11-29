/* ==========================================================================
 * UI — 画面遷移・共通部品（ボタン/モーダル/トースト/選択チップ/スライダー）
 *       単語パネル・キーボード＆指ガイド（タップ可能な仮想キーボード兼用）
 * ========================================================================== */
const UI = (() => {
  'use strict';
  const { el, clear } = Util;
  let root = null, live = null, toastHost = null;
  const stack = [];        // 画面履歴 { fn, params }
  let current = null;      // { fn, params, scope, node }

  function init() {
    root = document.getElementById('screen');
    live = document.getElementById('live');
    toastHost = document.getElementById('toasts');
    Errors.setNotifier((m, k) => toast(m, k));
  }
  /** 画面を表示。fn(params, scope) → Element */
  function show(fn, params = {}, opts = {}) {
    if (current) {
      current.scope.dispose();
      if (!opts.replace && !opts.root) stack.push({ fn: current.fn, params: current.params });
    }
    if (opts.root) stack.length = 0;
    const scope = new Util.Scope();
    let node;
    try { node = fn(params, scope); } catch (e) {
      Errors.report(e, 'screen');
      node = el('div', { class: 'panel center' }, [el('h2', { text: 'ごめんね、がめんを ひらけなかったよ。' }), button('ホームへ', { onClick: () => App.bus.emit('home') })]);
    }
    clear(root).appendChild(node);
    current = { fn, params, scope, node };
    root.scrollTop = 0; window.scrollTo(0, 0);
    // フォーカスを画面見出しへ（スクリーンリーダー・キーボード操作のため）
    const h = node.querySelector('h1, h2, [data-autofocus]');
    if (h) { if (!h.hasAttribute('tabindex')) h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); }
    return node;
  }
  function back() {
    if (closeModal()) return;
    if (current && current.params && current.params.onBack) { current.params.onBack(); return; }
    const prev = stack.pop();
    if (!prev) { App.bus.emit('home'); return; }
    Sound.play('back');
    if (current) current.scope.dispose();
    current = null;
    show(prev.fn, prev.params, { replace: true });
  }

  function button(label, o = {}) {
    const b = el('button', { type: 'button', class: 'btn ' + (o.kind || '') + (o.cls ? ' ' + o.cls : ''), 'aria-label': o.aria, title: o.title, disabled: o.disabled, 'aria-pressed': o.pressed === undefined ? undefined : String(!!o.pressed) }, [
      o.icon ? Art.icon(o.icon, o.iconSize || 22) : null, label ? el('span', { class: 'btn-label', text: label }) : null,
      o.badge ? el('span', { class: 'badge', text: o.badge }) : null,
    ]);
    if (o.onClick) b.addEventListener('click', (e) => { Sound.play('select'); o.onClick(e); });
    return b;
  }
  function header(title, o = {}) {
    return el('header', { class: 'topbar' }, [
      o.noBack ? el('span') : button('もどる', { icon: 'back', kind: 'ghost back-btn', onClick: () => back(), aria: 'もどる（Escキー）' }),
      el('h1', { class: 'title', text: title }),
      o.right || soundToggle(),
    ]);
  }
  function soundToggle() {
    const s = App.settings;
    const b = button('', { icon: s.mute ? 'mute' : 'sound', kind: 'ghost icon-only', aria: s.mute ? 'おとを だす' : 'おとを けす', pressed: !s.mute });
    b.addEventListener('click', () => {
      s.mute = !s.mute; App.saveSettings();
      b.replaceWith(soundToggle());
      if (!s.mute) Sound.startBgm('home');
    });
    return b;
  }

  function announce(msg) { if (!live) return; live.textContent = ''; setTimeout(() => { live.textContent = msg; }, 30); }
  function toast(msg, kind = 'info', ms = 2600) {
    if (!toastHost) return;
    const t = el('div', { class: 'toast ' + kind, role: kind === 'warn' ? 'alert' : 'status' }, [Art.icon(kind === 'warn' ? 'help' : kind === 'good' ? 'star' : 'check', 18), el('span', { text: msg })]);
    toastHost.appendChild(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 400); }, ms);
  }

  /* ---- モーダル（フォーカストラップ・Escで閉じる） ---- */
  let modal = null;
  function openModal({ title, body, actions = [], onClose, cls = '' }) {
    closeModal();
    const prevFocus = document.activeElement;
    const box = el('div', { class: 'modal ' + cls, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'modal-title' }, [
      el('h2', { id: 'modal-title', text: title, tabindex: '-1' }),
      el('div', { class: 'modal-body' }, body),
      el('div', { class: 'modal-actions' }, actions.map(a => button(a.label, { kind: a.kind || '', icon: a.icon, onClick: () => { if (a.onClick) a.onClick(); if (!a.keep) closeModal(); } }))),
    ]);
    const veil = el('div', { class: 'veil' }, box);
    veil.addEventListener('mousedown', (e) => { if (e.target === veil && !cls.includes('sticky')) closeModal(); });
    document.body.appendChild(veil);
    modal = { veil, onClose, prevFocus };
    const first = box.querySelector('.modal-actions button') || box.querySelector('h2');
    setTimeout(() => first && first.focus(), 30);
    return box;
  }
  function closeModal() {
    if (!modal) return false;
    const m = modal; modal = null;
    m.veil.remove();
    if (m.onClose) m.onClose();
    if (m.prevFocus && m.prevFocus.focus) m.prevFocus.focus();
    return true;
  }
  function trapFocus(e) {
    if (!modal || e.key !== 'Tab') return;
    const f = [...modal.veil.querySelectorAll('button, [href], input, select, [tabindex]:not([tabindex="-1"])')].filter(n => !n.disabled);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  const confirm = (title, text, okLabel = 'はい') => new Promise((resolve) => {
    let done = false;
    openModal({ title, body: el('p', { text }), actions: [{ label: 'やめる', kind: 'ghost', onClick: () => { done = true; resolve(false); } }, { label: okLabel, kind: 'primary', onClick: () => { done = true; resolve(true); } }], onClose: () => { if (!done) resolve(false); } });
  });

  /* ---- 入力部品 ---- */
  /** ラジオグループ（矢印キーで移動） */
  function chips(label, options, value, onChange, o = {}) {
    const group = el('div', { class: 'chips ' + (o.cls || ''), role: 'radiogroup', 'aria-label': label });
    const items = options.map(([v, text, icon]) => {
      const b = el('button', { type: 'button', role: 'radio', class: 'chip', 'aria-checked': String(v === value), tabindex: v === value ? '0' : '-1' }, [icon ? el('span', { class: 'chip-icon', text: icon, 'aria-hidden': 'true' }) : null, el('span', { text })]);
      b.addEventListener('click', () => select(v, b));
      return [v, b];
    });
    function select(v, b) {
      for (const [, x] of items) { x.setAttribute('aria-checked', 'false'); x.tabIndex = -1; }
      b.setAttribute('aria-checked', 'true'); b.tabIndex = 0; b.focus();
      Sound.play('select'); onChange(v);
    }
    group.addEventListener('keydown', (e) => {
      const i = items.findIndex(([, b]) => b === document.activeElement);
      if (i < 0) return;
      let j = -1;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') j = (i + 1) % items.length;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') j = (i - 1 + items.length) % items.length;
      if (j >= 0) { e.preventDefault(); select(items[j][0], items[j][1]); }
    });
    items.forEach(([, b]) => group.appendChild(b));
    if (!items.some(([v]) => v === value) && items[0]) items[0][1].tabIndex = 0;
    return el('div', { class: 'field' }, [el('div', { class: 'field-label', text: label }), group]);
  }
  function toggle(label, value, onChange, hint) {
    const id = 'tg' + Math.random().toString(36).slice(2, 8);
    const b = el('button', { type: 'button', role: 'switch', class: 'switch', 'aria-checked': String(!!value), id, 'aria-label': label });
    b.appendChild(el('span', { class: 'knob', 'aria-hidden': 'true' }));
    b.addEventListener('click', () => { const v = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', String(v)); Sound.play('select'); onChange(v); });
    return el('div', { class: 'field row' }, [el('label', { for: id, class: 'field-label' }, [label, hint ? el('small', { text: hint }) : null]), b]);
  }
  function slider(label, min, max, step, value, onChange, fmt = (v) => String(v)) {
    const id = 'sl' + Math.random().toString(36).slice(2, 8);
    const out = el('output', { for: id, text: fmt(value) });
    const inp = el('input', { type: 'range', id, min, max, step, value });
    inp.addEventListener('input', () => { out.textContent = fmt(+inp.value); onChange(+inp.value); });
    return el('div', { class: 'field' }, [el('label', { for: id, class: 'field-label' }, [label, ' ', out]), inp]);
  }
  function progressBar(v, max, label) {
    const pct = Math.round(Util.clamp(v / Math.max(1, max), 0, 1) * 100);
    const bar = el('div', { class: 'pbar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': String(max), 'aria-valuenow': String(Math.min(v, max)), 'aria-label': label || '' }, el('div', { class: 'pbar-fill' }));
    bar.firstChild.style.width = pct + '%';
    return bar;
  }

  /* ---- 単語パネル ---- */
  class WordPanel {
    constructor() {
      this.disp = el('div', { class: 'w-disp', lang: 'ja' });
      this.hint = el('div', { class: 'w-hint' });
      this.kDone = el('span', { class: 'k-done' }); this.kRest = el('span', { class: 'k-rest' });
      this.kana = el('div', { class: 'w-kana', 'aria-hidden': 'true' }, [this.kDone, this.kRest]);
      this.rTyped = el('span', { class: 'r-typed' }); this.rNext = el('span', { class: 'r-next' }); this.rRest = el('span', { class: 'r-rest' });
      this.roma = el('div', { class: 'w-roma', 'aria-hidden': 'true' }, [this.rTyped, this.rNext, this.rRest]);
      this.mark = el('div', { class: 'w-mark', 'aria-hidden': 'true' });
      this.seg = el('div', { class: 'w-seg', 'aria-hidden': 'true' });
      this.el = el('div', { class: 'word-panel', 'aria-live': 'off' }, [this.mark, this.disp, this.hint, this.kana, this.roma, this.seg]);
      this.segMode = false;
      this.item = null; this.s = null;
    }
    set(item, session, o = {}) {
      this.item = item; this.s = session;
      const st = App.settings;
      clear(this.disp);
      const furi = !item.en && KanjiGrades.hasKanji(item.d) && (st.furigana === 'always' || (st.furigana === 'auto' && (!st.showKana || item.kg > App.grade())));
      if (furi) this.disp.appendChild(el('ruby', {}, [item.d, el('rt', { text: item.r })]));
      else this.disp.textContent = item.d;
      this.disp.classList.toggle('long', item.d.length > 14);
      this.disp.classList.toggle('xlong', item.d.length > 34);
      this.hint.textContent = o.hideHint ? '' : (item.m || '');
      this.kana.hidden = !st.showKana || item.en || (!KanjiGrades.hasKanji(item.d) && !/[\u30A1-\u30FA]/.test(item.d));
      this.roma.hidden = !st.showRomaji && !o.forceRoma;
      // かなの下にローマ字を並べる表示（ことば・短い文）。長い文や英語は1行表示のまま
      this.segMode = !item.en && !st.kanaInput && (st.showRomaji || o.forceRoma) && item.r.length <= 24;
      this.seg.hidden = !this.segMode;
      if (this.segMode) { this.kana.hidden = true; this.roma.hidden = true; [this.rTyped, this.rNext, this.rRest, this.kDone, this.kRest].forEach(n => { n.textContent = ''; }); }
      this.el.classList.toggle('seg-on', this.segMode);
      this.lastDone = 0; this.popSeg = false;
      this.el.classList.remove('miss', 'done');
      this.update();
      announce(item.en ? `${item.d}、${item.m}` : item.d === item.r ? item.d : `${item.d}、よみは ${item.r}`);
    }
    update() {
      const s = this.s; if (!s) return;
      const pos = s.pos;
      this.kDone.textContent = s.original.slice(0, pos);
      this.kRest.textContent = s.original.slice(pos);
      if (App.settings.kanaInput) {
        this.rTyped.textContent = ''; this.rNext.textContent = s.original[pos] || ''; this.rRest.textContent = '';
        return;
      }
      if (this.segMode) { this.renderSeg(s); return; }
      const rem = s.remaining();
      this.rTyped.textContent = s.typed.slice(-28);
      this.rNext.textContent = rem.slice(0, 1).replace(' ', '␣');
      this.rRest.textContent = rem.slice(1);
    }
    renderSeg(s) {
      clear(this.seg);
      const segs = s.segments();
      const doneN = segs.filter(g => g.state === 'done').length;
      const popFrom = this.popSeg ? this.lastDone || 0 : doneN;
      this.popSeg = false; this.lastDone = doneN;
      segs.forEach((g, i) => {
        const r = el('span', { class: 'sr' });
        if (g.state === 'cur') r.append(el('span', { class: 'sr-t', text: g.r.slice(0, g.typed) }), el('span', { class: 'sr-n', text: g.r.slice(g.typed, g.typed + 1) }), g.r.slice(g.typed + 1));
        else r.textContent = g.r;
        this.seg.appendChild(el('span', { class: 'sg ' + g.state + (g.state === 'done' && i >= popFrom ? ' pop' : '') }, [el('span', { class: 'sk', text: g.k }), r]));
      });
    }
    miss() {
      this.el.classList.remove('miss'); void this.el.offsetWidth; this.el.classList.add('miss');
      this.mark.textContent = '✗';
    }
    ok() { if (this.mark.textContent) this.mark.textContent = ''; }
    done() { this.el.classList.add('done'); this.mark.textContent = '✓'; }
    clear() { this.item = null; this.s = null; [this.disp, this.hint, this.kDone, this.kRest, this.rTyped, this.rNext, this.rRest].forEach(n => { n.textContent = ''; }); clear(this.seg); }
  }

  /* ---- キーボード＆指ガイド ---- */
  const ROWS = [['1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-'], ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '['], ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';', "'"], ['z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/'], [' ']];
  const FINGER = {};
  const FMAP = { lp: '1qaz', lr: '2wsx', lm: '3edc', li: '45rtfgvb', ri: '67yuhjnm', rm: '8ik,', rr: '9ol.', rp: "0-p[;'/" };
  for (const f of Object.keys(FMAP)) for (const ch of FMAP[f]) FINGER[ch] = f;
  FINGER[' '] = 'th';
  const SHIFTED = { '!': '1', '?': '/', '(': '8', ')': '9', '~': '-', ':': ';', '=': '-', '+': ';', ']': '[' };
  const FNAME = { lp: 'ひだり こゆび', lr: 'ひだり くすりゆび', lm: 'ひだり なかゆび', li: 'ひだり ひとさしゆび', ri: 'みぎ ひとさしゆび', rm: 'みぎ なかゆび', rr: 'みぎ くすりゆび', rp: 'みぎ こゆび', th: 'おやゆび' };

  class Keyboard {
    constructor(onTap) {
      this.keys = new Map();
      this.onTap = onTap;
      this.board = el('div', { class: 'kbd', 'aria-hidden': 'true' });
      ROWS.forEach((row, ri) => {
        const r = el('div', { class: 'kbd-row r' + ri });
        for (const k of row) {
          const label = k === ' ' ? 'スペース' : k.toUpperCase();
          const kd = el('button', { type: 'button', class: 'key f-' + FINGER[k] + (k === 'f' || k === 'j' ? ' home-bump' : '') + (k === ' ' ? ' space' : ''), tabindex: '-1', 'data-k': k }, el('span', { text: label }));
          kd.addEventListener('pointerdown', (e) => { if (!this.tappable) return; e.preventDefault(); kd.classList.add('tap'); setTimeout(() => kd.classList.remove('tap'), 120); this.onTap && this.onTap(k); });
          this.keys.set(k, kd); r.appendChild(kd);
        }
        this.board.appendChild(r);
      });
      this.hands = this.buildHands();
      this.fingerLabel = el('div', { class: 'finger-label', 'aria-hidden': 'true' });
      this.el = el('div', { class: 'kbd-wrap' }, [this.board, el('div', { class: 'hands-row' }, [this.hands, this.fingerLabel])]);
      this.cur = null; this.tappable = false;
    }
    buildHands() {
      const s = Util.svg('svg', { viewBox: '0 0 320 90', class: 'hands', 'aria-hidden': 'true', focusable: 'false' });
      this.fingers = {};
      const hand = (ox, order, mirror) => {
        s.appendChild(Util.svg('rect', { x: ox + 22, y: 46, width: 96, height: 40, rx: 20, class: 'palm' }));
        const xs = [0, 22, 44, 66], hs = [30, 40, 44, 40];
        order.forEach((f, i) => {
          const x = ox + (mirror ? 120 - xs[i] - 22 : xs[i] + 18);
          const r = Util.svg('rect', { x, y: 50 - hs[i], width: 18, height: hs[i] + 8, rx: 9, class: 'finger f-' + f });
          this.fingers[f] = r; s.appendChild(r);
        });
        const th = Util.svg('rect', { x: ox + (mirror ? 8 : 112), y: 56, width: 34, height: 16, rx: 8, class: 'finger f-th', transform: `rotate(${mirror ? 25 : -25} ${ox + (mirror ? 25 : 129)} 64)` });
        s.appendChild(th); this.fingers.th.push(th);
      };
      this.fingers.th = [];
      hand(0, ['lp', 'lr', 'lm', 'li'], false);
      hand(170, ['rp', 'rr', 'rm', 'ri'], true);
      return s;
    }
    setTappable(v) { this.tappable = v; this.el.classList.toggle('tappable', v); this.board.setAttribute('aria-hidden', 'true'); }
    highlight(ch, missed) {
      if (this.cur) for (const n of this.cur) n.classList.remove('next', 'missed');
      this.cur = [];
      if (!ch) { this.fingerLabel.textContent = ''; return; }
      let k = ch.toLowerCase(); let shift = false;
      if (SHIFTED[k]) { k = SHIFTED[k]; shift = true; }
      const kd = this.keys.get(k);
      if (kd) { kd.classList.add('next'); if (missed) kd.classList.add('missed'); this.cur.push(kd); }
      const f = FINGER[k];
      const fs = f === 'th' ? this.fingers.th : f ? [this.fingers[f]] : [];
      for (const n of fs) { n.classList.add('next'); this.cur.push(n); }
      this.fingerLabel.textContent = f ? `${shift ? 'シフト＋' : ''}${FNAME[f]}` : '';
    }
    press(ch, ok) {
      const kd = this.keys.get((SHIFTED[ch] || ch || '').toLowerCase());
      if (!kd) return;
      kd.classList.remove('hit', 'bad'); void kd.offsetWidth; kd.classList.add(ok ? 'hit' : 'bad');
    }
  }

  return { init, show, back, button, header, soundToggleExport: () => soundToggle(), announce, toast, openModal, closeModal, confirm, chips, toggle, slider, progressBar, WordPanel, Keyboard, FINGER, trapFocus, get current() { return current; }, get modalOpen() { return !!modal; } };
})();
