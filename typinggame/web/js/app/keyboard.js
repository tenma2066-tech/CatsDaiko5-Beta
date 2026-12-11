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

/** 両手のイラスト。指を色分けし、使う指を光らせる。
 *  ひとつながりの手（輪郭 → 指の色 → 手のひら の順に重ねる）。右手は左手を左右反転。 */
export function createHands() {
  // 指：x（付け根の中心）・長さ・傾き。付け根は手のひらの中に かくれる
  const F = [
    { f: '4', x: 21, len: 30, rot: -14 }, { f: '3', x: 35, len: 39, rot: -5 },
    { f: '2', x: 50, len: 43, rot: 0 }, { f: '1', x: 65, len: 38, rot: 6 },
  ];
  const base = 60;
  const finger = ({ f, x, len, rot }, side, cls, extra = '') =>
    `<rect class="${cls} f-${f}" ${extra} data-f="${side + f}" x="${x - 7.5}" y="${base - len}" width="15" height="${len + 12}" rx="7.5" transform="rotate(${rot} ${x} ${base})"/>`;
  const thumb = (side, cls) => `<rect class="${cls} f-0" data-f="T" x="76" y="66" width="15" height="27" rx="7.5" transform="rotate(34 83.5 79.5)"/>`;
  const palm = 'M12 62 Q12 52 22 52 L68 52 Q78 52 78 62 L78 80 Q78 100 56 100 L34 100 Q12 100 12 80 Z';
  const hand = (side) => {
    const flip = side === 'R' ? 'transform="translate(200,0) scale(-1,1)"' : 'transform="translate(4,0)"';
    const outline = F.map(x => finger(x, side, 'hd-out')).join('') + thumb(side, 'hd-out') + `<path class="hd-out" d="${palm}"/>`;
    const fills = F.map(x => finger(x, side, 'hd-finger')).join('') + thumb(side, 'hd-finger');
    const tips = F.map(({ f, x, len, rot }) => `<rect class="hd-nail f-${f}" data-f="${side + f}" x="${x - 4.5}" y="${base - len + 3}" width="9" height="8" rx="4" transform="rotate(${rot} ${x} ${base})"/>`).join('');
    return `<g ${flip}>${outline}${fills}<path class="hd-palm" d="${palm}"/>${tips}</g>`;
  };
  const el = svg(`<svg class="hands" viewBox="0 0 200 104" aria-hidden="true">
    ${hand('L')}
    ${hand('R')}
  </svg>`);
  // 右手は左右反転して右側に置く（上の flip は 200 幅基準）
  const label = h('div.hands-label', { 'aria-hidden': 'true' });
  const wrap = h('div.hands-wrap', el, label);
  function show(ch) {
    const f = fingerOf(ch);
    el.querySelectorAll('.hd-finger, .hd-nail, .hd-out').forEach(x => x.classList.toggle('is-on', !!f && x.dataset.f === f));
    const kf = keyFor(ch);
    label.textContent = f ? fingerName(f) + (kf && kf.shift ? t(' ＋ シフト', ' ＋ Shift') : '') : '';
    label.className = 'hands-label ' + (f ? fingerClass(f) : '');
  }
  return { el: wrap, show };
}
