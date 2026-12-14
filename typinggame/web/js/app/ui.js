// 共通の部品：画面の枠・ボタン・切り替え・おしらせ・ダイアログ。
import { h, $ } from './dom.js';
import { icon } from './mascot.js';
import { go, buildingRoute } from './router.js';
import { parentRoute } from './shell.js';
import { sfx } from './audio.js';
import { t } from './text.js';

/** 画面の見出し（もどるボタンつき） */
export function screenHead(title, { back = 'auto', sub = '', extra = null } = {}) {
  if (back === 'auto') back = parentRoute(buildingRoute());
  return h('header.sc-head',
    back ? h('button.btn-icon.sc-back', { type: 'button', 'aria-label': t('もどる', '戻る'), onclick: () => { sfx.click(); go(back); } }, icon('back')) : null,
    h('div.sc-titles', h('h1.sc-title', title), sub ? h('p.sc-sub', sub) : null),
    extra,
  );
}

export function button(label, { kind = 'primary', size = '', icon: ic = null, onclick, type = 'button', attrs = {} } = {}) {
  return h(`button.btn.btn-${kind}${size ? '.btn-' + size : ''}`, {
    type, ...attrs,
    onclick: onclick ? (e) => { sfx.click(); onclick(e); } : undefined,
  }, ic ? icon(ic, 20) : null, h('span', label));
}

/**
 * 切り替え（ラジオボタン相当）。options: [{ id, label }]
 */
export function segmented(name, options, value, onChange, { label = '' } = {}) {
  const lens = h('span.seg-lens', { 'aria-hidden': 'true' });
  const wrap = h('div.seg', { role: 'radiogroup', 'aria-label': label || name }, lens);
  let moveT = 0, placed = false;
  // 選択中の ボタンの 位置と 大きさを CSS に わたす（粒が そこへ すべる）
  const place = (animate) => {
    const on = btns.find(b => b.getAttribute('aria-checked') === 'true');
    if (!on || !on.offsetWidth) return;
    for (const [k, v] of [['x', on.offsetLeft], ['y', on.offsetTop], ['w', on.offsetWidth], ['h', on.offsetHeight]]) wrap.style.setProperty('--seg-' + k, v + 'px');
    if (animate && placed) { wrap.dataset.move = '1'; clearTimeout(moveT); moveT = setTimeout(() => { delete wrap.dataset.move; }, 450); }
    placed = true;
  };
  const btns = options.map(o => h('button.seg-btn', {
    type: 'button', role: 'radio', 'aria-checked': String(o.id === value), dataset: { v: o.id },
    onclick: () => { set(o.id); sfx.click(); onChange(o.id); },
  }, o.label));
  function set(v) { btns.forEach(b => { const on = b.dataset.v === String(v); b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; }); place(true); }
  wrap.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    const i = btns.findIndex(b => b.getAttribute('aria-checked') === 'true');
    const j = (i + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1) + btns.length) % btns.length;
    btns[j].click(); btns[j].focus();
  });
  btns.forEach(b => wrap.appendChild(b));
  set(value);
  try { new ResizeObserver(() => place(false)).observe(wrap); } catch { /* 古い ブラウザ：粒は 出ない（文字色で 分かる） */ }
  return wrap;
}

/**
 * ひょうじを えらぶ（洗練＝ガラスが 光って うごく／軽量＝さくさく）。value: 'full' | 'lite'
 */
export function glassPick(value, onChange, { recommend = '' } = {}) {
  const OPTS = [
    { id: 'full', title: t('せんれん', '洗練'), desc: t('ガラスが ひかって なめらかに うごく。あたらしい パソコンむき', 'ガラスが光って、なめらかに動きます。新しめのパソコン向き') },
    { id: 'lite', title: t('けいりょう', '軽量'), desc: t('ふるい パソコンでも さくさく うごく', '古いパソコンでも軽く動きます') },
  ];
  const btns = OPTS.map(o => h('button.glass-opt', {
    type: 'button', role: 'radio', 'aria-checked': String(o.id === value), dataset: { glassOpt: o.id },
    onclick: () => { sfx.click(); set(o.id); onChange(o.id); },
  },
    h('span.glass-opt-pv', { 'aria-hidden': 'true' }),
    h('span.glass-opt-t', o.title),
    h('span.glass-opt-d', o.desc),
    o.id === recommend ? h('span.glass-opt-rec', t('おすすめ', 'おすすめ')) : null,
  ));
  function set(v) { btns.forEach(b => { const on = b.dataset.glassOpt === v; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; }); }
  const wrap = h('div.glass-pick', { role: 'radiogroup', 'aria-label': t('ひょうじ', '表示') }, btns);
  wrap.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    const j = btns.findIndex(b => b.getAttribute('aria-checked') === 'true') === 0 ? 1 : 0;
    btns[j].click(); btns[j].focus();
  });
  set(value);
  return wrap;
}

export function toggle(labelText, checked, onChange, { hint = '' } = {}) {
  const id = 'tg-' + Math.random().toString(36).slice(2, 8);
  const input = h('input.sw-input', { type: 'checkbox', id, role: 'switch', checked: !!checked, onchange: (e) => { sfx.click(); onChange(e.target.checked); } });
  return h('label.sw', { for: id }, h('span.sw-text', h('span.sw-label', labelText), hint ? h('span.sw-hint', hint) : null), input, h('span.sw-track', { 'aria-hidden': 'true' }, h('span.sw-thumb')));
}

/* おしらせ（読み上げあり） */
export function toast(msg, kind = 'info', ms = 3200) {
  let box = $('#toasts');
  if (!box) { box = h('div#toasts', { role: 'status', 'aria-live': 'polite' }); document.body.appendChild(box); }
  const el = h('div.toast.toast-' + kind, msg);
  box.appendChild(el);
  // 一度に たくさん出たら 古いものから けす（見出しを かくさない）
  while (box.children.length > 3) box.firstChild.remove();
  setTimeout(() => { el.classList.add('is-out'); setTimeout(() => el.remove(), 400); }, ms);
}

/** ダイアログ（ネイティブ <dialog>）。actions: [{ label, kind, value }] → 押された value を返す */
export function dialog({ title, body, actions = [{ label: 'OK', kind: 'primary', value: true }], dismissible = true, cls = '' }) {
  return new Promise(resolve => {
    const dlg = h('dialog.dlg' + (cls ? '.' + cls : ''), { 'aria-labelledby': 'dlg-title' },
      h('h2#dlg-title.dlg-title', title),
      h('div.dlg-body', body),
      h('div.dlg-actions', actions.map(a => button(a.label, { kind: a.kind || 'ghost', onclick: () => close(a.value) }))),
    );
    function close(v) { dlg.close(); dlg.remove(); resolve(v); }
    dlg.addEventListener('cancel', (e) => { if (!dismissible) e.preventDefault(); else { e.preventDefault(); close(null); } });
    document.body.appendChild(dlg);
    dlg.showModal();
    dlg.querySelector('.dlg-actions .btn-primary, .dlg-actions .btn')?.focus();
  });
}

/** スマホなど（キーボードがなさそう）か */
export function likelyNoKeyboard() {
  try { return matchMedia('(hover: none) and (pointer: coarse)').matches; } catch { return false; }
}

export function keyboardNotice() {
  return h('div.notice.notice-kb', { role: 'note' },
    icon('key', 22),
    h('p', t('この ゲームは キーボードで あそぶよ。パソコンや キーボードを つないだ タブレットで あそんでね。メニューや ランキングは みられるよ。',
      'このゲームはキーボードで遊びます。パソコンかキーボード付きのタブレットで遊んでください。メニュー・ランキング・アカウントはスマホでも使えます。')));
}

/** カード状のボタン */
export function card({ title, desc = '', ic = '', onclick, cls = '', badge = '', attrs = {} }) {
  return h('button.card' + (cls ? '.' + cls : ''), { type: 'button', onclick: () => { sfx.click(); onclick?.(); }, ...attrs },
    ic ? h('span.card-ic', icon(ic, 28)) : null,
    h('span.card-body', h('span.card-title', title), desc ? h('span.card-desc', desc) : null),
    badge ? h('span.card-badge', badge) : null,
  );
}
