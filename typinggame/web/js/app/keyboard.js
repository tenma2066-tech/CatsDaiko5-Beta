// 画面のキーボード・ゆびガイド・ミスのヒートマップ。
import { h, svg } from './dom.js';
import { t } from './text.js';

export const ROWS = [
  ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-'],
  ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
  ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';'],
  ['z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/'],
];

// 指：L/R + 0親指 1人さし 2中 3薬 4小
const FINGER = {};
const put = (keys, f) => [...keys].forEach(k => { FINGER[k] = f; });
put('1qaz', 'L4'); put('2wsx', 'L3'); put('3edc', 'L2'); put('45rtfgvb', 'L1');
put('67yuhjnm', 'R1'); put('8ik,', 'R2'); put('9ol.', 'R3'); put('0-p;/', 'R4');
FINGER[' '] = 'T';

export const FINGER_NAMES = {
  L4: ['ひだり こゆび', '左 小指'], L3: ['ひだり くすりゆび', '左 薬指'], L2: ['ひだり なかゆび', '左 中指'], L1: ['ひだり ひとさしゆび', '左 人さし指'],
  R1: ['みぎ ひとさしゆび', '右 人さし指'], R2: ['みぎ なかゆび', '右 中指'], R3: ['みぎ くすりゆび', '右 薬指'], R4: ['みぎ こゆび', '右 小指'],
  T: ['おやゆび', '親指'],
};

const SHIFTED = { '!': '1', '"': '2', '#': '3', '$': '4', '%': '5', '&': '6', "'": '7', '(': '8', ')': '9', '?': '/', '<': ',', '>': '.', '_': '-', ':': ';', '+': ';' };

/** 文字 → { key, shift }（キーボードに無い文字は null） */
export function keyFor(ch) {
  if (ch == null) return null;
  if (ch === ' ') return { key: ' ', shift: false };
  if (/^[A-Z]$/.test(ch)) return { key: ch.toLowerCase(), shift: true };
  const lo = ch.toLowerCase();
  if (FINGER[lo]) return { key: lo, shift: false };
  if (SHIFTED[ch]) return { key: SHIFTED[ch], shift: true };
  return null;
}

export function fingerOf(ch) {
  const k = keyFor(ch);
  return k ? FINGER[k.key] : null;
}

export function fingerName(f) {
  const n = FINGER_NAMES[f];
  return n ? t(n[0], n[1]) : '';
}

const fingerClass = (f) => f ? 'f-' + f.slice(1) : '';

/** キーボード表示。戻り値の el と操作関数 */
export function createKeyboard({ mini = false } = {}) {
  const keyEls = {};
  const rows = ROWS.map((row, ri) => h('div.kb-row', { dataset: { row: ri } },
    ri === 3 ? h('span.kb-key.kb-shift.f-4', { dataset: { k: 'ShiftL' } }, 'Shift') : null,
    row.map(k => {
      const el = h('span.kb-key.' + fingerClass(FINGER[k]), { dataset: { k } },
        h('span.kb-cap', k === ';' ? ';' : k.toUpperCase()),
        (k === 'f' || k === 'j') ? h('span.kb-bump') : null);
      keyEls[k] = el;
      return el;
    }),
    ri === 3 ? h('span.kb-key.kb-shift.f-4', { dataset: { k: 'ShiftR' } }, 'Shift') : null,
  ));
  const space = h('span.kb-key.kb-space.f-0', { dataset: { k: ' ' } }, h('span.kb-cap', t('スペース', 'Space')));
  keyEls[' '] = space;
  const el = h('div.kb' + (mini ? '.kb-mini' : ''), { 'aria-hidden': 'true' }, rows, h('div.kb-row', space));
  const shiftL = el.querySelector('[data-k="ShiftL"]'), shiftR = el.querySelector('[data-k="ShiftR"]');

  let lit = [];
  function highlight(chars) {
    lit.forEach(e => e.classList.remove('is-next', 'is-alt'));
    lit = [];
    shiftL.classList.remove('is-next'); shiftR.classList.remove('is-next');
    (chars || []).forEach((ch, i) => {
      const kf = keyFor(ch); if (!kf) return;
      const e = keyEls[kf.key]; if (!e) return;
      e.classList.add(i === 0 ? 'is-next' : 'is-alt'); lit.push(e);
      if (i === 0 && kf.shift) {
        // 反対の手でシフト
        const side = (FINGER[kf.key] || 'L')[0] === 'L' ? shiftR : shiftL;
        side.classList.add('is-next');
      }
    });
  }
  function flash(ch, ok) {
    const kf = keyFor(ch); const e = kf && keyEls[kf.key];
    if (!e) return;
    const c = ok ? 'is-hit' : 'is-miss';
    e.classList.remove('is-hit', 'is-miss'); void e.offsetWidth; e.classList.add(c);
    setTimeout(() => e.classList.remove(c), 220);
  }
  /** ミスのヒートマップ：{ key: 回数 } */
  function heat(map) {
    const max = Math.max(1, ...Object.values(map || {}));
    Object.entries(keyEls).forEach(([k, e]) => {
      const n = (map && map[k]) || 0;
      e.style.removeProperty('--heat');
      e.classList.toggle('is-heat', n > 0);
      e.querySelector('.kb-count')?.remove();
      if (n > 0) {
        e.style.setProperty('--heat', String(0.25 + 0.75 * n / max));
        e.appendChild(h('span.kb-count', String(n)));
      }
    });
    el.classList.add('kb-heatmap');
  }
  return { el, highlight, flash, heat };
}

/** 両手のイラスト。指を色分けし、使う指を光らせる */
export function createHands() {
  // 指：x 位置・長さ・傾き
  const F = [
    { f: '4', x: 22, len: 28, rot: -10 }, { f: '3', x: 37, len: 38, rot: -4 },
    { f: '2', x: 52, len: 42, rot: 0 }, { f: '1', x: 67, len: 37, rot: 5 }, { f: '0', x: 78, len: 16, rot: 38, y: 74 },
  ];
  const hand = (side) => {
    const flip = side === 'R' ? 'transform="translate(200,0) scale(-1,1)"' : '';
    const fingers = F.map(({ f, x, len, rot, y = 54 }) =>
      `<rect class="hd-finger f-${f}" data-f="${f === '0' ? 'T' : side + f}" x="${x - 7}" y="${y - len}" width="14" height="${len + 14}" rx="7" transform="rotate(${rot} ${x} ${y})"/>`).join('');
    return `<g ${flip}><g transform="translate(${side === 'R' ? 0 : 0},0)">${fingers}<path class="hd-palm" d="M16 56 Q16 48 26 48 L70 48 Q80 48 80 58 L80 78 Q80 98 58 98 L38 98 Q16 98 16 80 Z"/></g></g>`;
  };
  const el = svg(`<svg class="hands" viewBox="0 0 200 100" aria-hidden="true">
    <g transform="translate(0,2)">${hand('L')}</g>
    <g transform="translate(0,2)">${hand('R')}</g>
  </svg>`);
  // 右手は左右反転して右側に置く（上の flip は 200 幅基準）
  const label = h('div.hands-label', { 'aria-hidden': 'true' });
  const wrap = h('div.hands-wrap', el, label);
  function show(ch) {
    const f = fingerOf(ch);
    el.querySelectorAll('.hd-finger').forEach(x => x.classList.toggle('is-on', !!f && x.dataset.f === f));
    // 親指はどちらでも
    if (f === 'T') el.querySelectorAll('.hd-finger.f-0').forEach(x => x.classList.add('is-on'));
    const kf = keyFor(ch);
    label.textContent = f ? fingerName(f) + (kf && kf.shift ? t(' ＋ シフト', ' ＋ Shift') : '') : '';
    label.className = 'hands-label ' + (f ? fingerClass(f) : '');
  }
  return { el: wrap, show };
}
