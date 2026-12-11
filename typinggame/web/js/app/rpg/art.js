// タイピングRPG の絵（すべてオリジナルのインライン SVG。利用者の文字列は入れない）。
import { svg } from '../dom.js';

let uid = 0;

/* ---------- 目と口 ---------- */
function eyes(cx, cy, gap, r, angry) {
  const brow = angry
    ? `<path d="M${cx - gap - r * 1.3} ${cy - r * 1.9} L${cx - gap + r * 1.1} ${cy - r * 1.1}" class="mo-line"/>
       <path d="M${cx + gap + r * 1.3} ${cy - r * 1.9} L${cx + gap - r * 1.1} ${cy - r * 1.1}" class="mo-line"/>`
    : '';
  return `${brow}
    <ellipse cx="${cx - gap}" cy="${cy}" rx="${r}" ry="${r * 1.2}" fill="#fff"/>
    <ellipse cx="${cx + gap}" cy="${cy}" rx="${r}" ry="${r * 1.2}" fill="#fff"/>
    <circle class="mo-pupil" cx="${cx - gap - r * 0.2}" cy="${cy + r * 0.15}" r="${r * 0.55}" fill="#231A2E"/>
    <circle class="mo-pupil" cx="${cx + gap - r * 0.2}" cy="${cy + r * 0.15}" r="${r * 0.55}" fill="#231A2E"/>
    <circle cx="${cx - gap - r * 0.4}" cy="${cy - r * 0.2}" r="${r * 0.2}" fill="#fff"/>
    <circle cx="${cx + gap - r * 0.4}" cy="${cy - r * 0.2}" r="${r * 0.2}" fill="#fff"/>`;
}
const mouth = (cx, cy, w, angry) => angry
  ? `<path d="M${cx - w} ${cy + 2} q${w} -7 ${w * 2} 0" class="mo-line"/><path d="M${cx - w * 0.5} ${cy - 1} l2 4 l2 -4" fill="#fff"/>`
  : `<path d="M${cx - w} ${cy} q${w} ${w * 0.8} ${w * 2} 0" class="mo-line"/>`;

/* ---------- 形ごとの体 ---------- */
const BODIES = {
  blob: (a, id) => `
    <path d="M20 92 C14 60 30 28 60 28 C90 28 106 60 100 92 C92 100 84 94 78 100 C70 94 62 102 54 96 C46 102 38 94 30 100 C26 96 22 98 20 92 Z" fill="url(#g${id})"/>
    ${a.stripe ? '<path d="M28 58 H92 M24 72 H96 M30 86 H90" stroke="rgba(0,0,0,.16)" stroke-width="5" stroke-dasharray="6 5"/>' : ''}
    <ellipse cx="44" cy="42" rx="10" ry="6" fill="#fff" opacity=".35"/>
    ${eyes(60, 60, 13, 7, a.angry)}${mouth(60, 78, 7, a.angry)}`,
  wing: (a, id) => `
    <path class="mo-wingL" d="M40 60 C20 40 4 46 2 62 C12 60 14 70 24 68 C26 78 36 76 40 72 Z" fill="${a.c2}"/>
    <path class="mo-wingR" d="M80 60 C100 40 116 46 118 62 C108 60 106 70 96 68 C94 78 84 76 80 72 Z" fill="${a.c2}"/>
    <ellipse cx="60" cy="64" rx="27" ry="30" fill="url(#g${id})"/>
    ${a.stripe ? '<path d="M36 64 H84 M38 76 H82" stroke="#3B3550" stroke-width="6"/>' : ''}
    <path d="M44 38 L40 24 L52 34 Z M76 38 L80 24 L68 34 Z" fill="${a.c2}"/>
    ${eyes(60, 56, 11, 6.5, a.angry)}<path d="M56 70 l4 6 l4 -6 Z" fill="#F6B13C"/>`,
  rock: (a, id) => `
    <path d="M18 96 L26 52 L46 30 L78 32 L98 56 L104 96 Z" fill="url(#g${id})"/>
    ${a.spike ? '<path d="M34 40 L30 14 L44 34 Z M58 30 L62 4 L70 31 Z M84 42 L96 18 L94 50 Z" fill="' + a.c1 + '" stroke="' + a.c2 + '" stroke-width="2"/>' : '<path d="M30 70 l10 6 M80 52 l8 -4 M72 86 l10 2" class="mo-line" opacity=".45"/>'}
    ${eyes(60, 62, 14, 6.5, a.angry)}${mouth(60, 80, 8, a.angry)}`,
  shroom: (a, id) => `
    <rect x="40" y="62" width="40" height="40" rx="16" fill="${a.c2}"/>
    <path d="M10 66 C10 30 34 16 60 16 C86 16 110 30 110 66 C92 72 28 72 10 66 Z" fill="url(#g${id})"/>
    <circle cx="36" cy="40" r="8" fill="#fff" opacity=".8"/><circle cx="70" cy="30" r="6" fill="#fff" opacity=".8"/><circle cx="88" cy="52" r="7" fill="#fff" opacity=".8"/>
    ${eyes(60, 82, 10, 5.5, a.angry)}${mouth(60, 95, 5, a.angry)}`,
  mole: (a, id) => `
    <path d="M22 104 C18 60 34 26 60 26 C86 26 102 60 98 104 Z" fill="url(#g${id})"/>
    <path d="M38 104 C40 82 80 82 82 104 Z" fill="#E9C9A6"/>
    <path d="M14 84 l10 -6 l2 10 l8 -6 l0 12 Z M106 84 l-10 -6 l-2 10 l-8 -6 l0 12 Z" fill="#F2D3B3"/>
    ${eyes(60, 52, 13, 5, a.angry)}
    <ellipse cx="60" cy="68" rx="9" ry="6.5" fill="#F07C8C"/>${mouth(60, 80, 6, a.angry)}`,
  crab: (a, id) => `
    <path class="mo-clawL" d="M26 50 C6 46 4 24 18 18 C16 30 24 34 30 30 C34 40 32 46 26 50 Z" fill="${a.c1}"/>
    <path class="mo-clawR" d="M94 50 C114 46 116 24 102 18 C104 30 96 34 90 30 C86 40 88 46 94 50 Z" fill="${a.c1}"/>
    <path d="M24 84 l-14 12 M30 90 l-10 14 M96 84 l14 12 M90 90 l10 14" stroke="${a.c2}" stroke-width="6" stroke-linecap="round"/>
    <ellipse cx="60" cy="74" rx="40" ry="26" fill="url(#g${id})"/>
    <path d="M48 52 V38 M72 52 V38" stroke="${a.c2}" stroke-width="5"/>
    ${eyes(60, 38, 12, 6, a.angry)}${mouth(60, 80, 8, a.angry)}`,
  jelly: (a, id) => `
    <path class="mo-tent" d="M34 72 C30 88 40 96 34 112 M50 74 C46 92 56 100 50 114 M70 74 C74 92 64 100 70 114 M86 72 C90 88 80 96 86 112" stroke="${a.c2}" stroke-width="5" fill="none" stroke-linecap="round"/>
    <path d="M16 76 C16 36 36 18 60 18 C84 18 104 36 104 76 C92 82 28 82 16 76 Z" fill="url(#g${id})" opacity=".95"/>
    <ellipse cx="44" cy="36" rx="12" ry="6" fill="#fff" opacity=".4"/>
    ${eyes(60, 54, 13, 6, a.angry)}${mouth(60, 68, 6, a.angry)}`,
  octo: (a, id) => `
    <path class="mo-tent" d="M26 80 C10 96 22 110 8 116 M42 86 C34 104 44 112 34 118 M60 88 C60 104 64 112 58 118 M78 86 C86 104 76 112 86 118 M94 80 C110 96 98 110 112 116" stroke="${a.c2}" stroke-width="9" fill="none" stroke-linecap="round"/>
    <path d="M14 70 C10 30 34 8 60 8 C86 8 110 30 106 70 C100 92 20 92 14 70 Z" fill="url(#g${id})"/>
    <circle cx="30" cy="66" r="4" fill="#fff" opacity=".45"/><circle cx="90" cy="66" r="4" fill="#fff" opacity=".45"/>
    ${eyes(60, 46, 16, 8, a.angry)}${mouth(60, 70, 8, a.angry)}`,
  golem: (a, id) => `
    <path d="M6 70 L22 48 L34 56 L30 92 L14 96 Z M114 70 L98 48 L86 56 L90 92 L106 96 Z" fill="${a.c2}"/>
    <path d="M26 112 L30 44 L44 22 L76 22 L90 44 L94 112 Z" fill="url(#g${id})"/>
    <path d="M44 22 L50 8 L56 22 Z M64 22 L72 6 L76 22 Z" fill="${a.c1}" stroke="${a.c2}" stroke-width="2"/>
    <path d="M36 92 L56 84 L52 98 Z M70 96 L86 86" stroke="rgba(255,255,255,.55)" stroke-width="3" fill="none"/>
    ${eyes(60, 50, 13, 6.5, true)}${mouth(60, 70, 9, true)}`,
  king: (a, id) => `
    <path d="M10 112 C14 70 26 52 60 52 C94 52 106 70 110 112 Z" fill="#7A1F3D"/>
    <path d="M18 106 C18 60 34 34 60 34 C86 34 102 60 102 106 C90 114 30 114 18 106 Z" fill="url(#g${id})"/>
    <path d="M26 66 H94 M22 82 H98 M24 98 H96" stroke="rgba(255,255,255,.14)" stroke-width="5" stroke-dasharray="8 6"/>
    <path d="M36 34 L32 10 L46 22 L60 4 L74 22 L88 10 L84 34 Z" fill="#F7C844" stroke="#B8860B" stroke-width="2"/>
    <circle cx="60" cy="22" r="4" fill="#E8456B"/>
    ${eyes(60, 60, 15, 7.5, true)}${mouth(60, 84, 10, true)}`,
};

/**
 * てきの絵。boss は大きめ＋オーラ。
 * @param {{shape:string,c1:string,c2:string}} a
 */
export function monster(a, { size = 160, boss = false, label = '' } = {}) {
  const id = ++uid;
  const angry = boss || a.angry;
  const body = (BODIES[a.shape] || BODIES.blob)({ ...a, angry }, id);
  const el = svg(`<svg class="mo mo-${a.shape}${boss ? ' mo-boss' : ''}" viewBox="0 0 120 120" width="${size}" height="${size}" ${label ? 'role="img"' : 'aria-hidden="true"'}>
    ${label ? '<title></title>' : ''}
    <defs><radialGradient id="g${id}" cx="40%" cy="30%" r="80%"><stop offset="0" stop-color="${a.c1}"/><stop offset="1" stop-color="${a.c2}"/></radialGradient></defs>
    <ellipse cx="60" cy="114" rx="38" ry="5" class="mo-shadow"/>
    <g class="mo-body">${body}</g>
  </svg>`);
  if (label) el.querySelector('title').textContent = label;
  return el;
}

/* ---------- 背景（章ごと） ---------- */
const SCENES = {
  meadow: { sky: ['#BDE8FF', '#EAF8FF'], far: '#A8DCA0', near: '#7CC46E', deco: 'flowers' },
  forest: { sky: ['#9FD5B5', '#E3F4E2'], far: '#4E9A6A', near: '#2F7A50', deco: 'trees' },
  sea:    { sky: ['#8FD3FF', '#FFF2D6'], far: '#4AA8E0', near: '#F3D9A4', deco: 'waves' },
  snow:   { sky: ['#B7C9E8', '#F2F7FF'], far: '#DCE8F7', near: '#FFFFFF', deco: 'peaks' },
  castle: { sky: ['#3B2E63', '#8E6BB8'], far: '#2A2147', near: '#4A3B78', deco: 'castle' },
};

export function scene(name) {
  const s = SCENES[name] || SCENES.meadow;
  const id = ++uid;
  const deco = {
    flowers: '<g opacity=".9"><circle cx="60" cy="168" r="4" fill="#FF8FB3"/><circle cx="140" cy="176" r="4" fill="#FFD93D"/><circle cx="420" cy="170" r="4" fill="#FF8FB3"/><circle cx="520" cy="178" r="4" fill="#fff"/><circle cx="300" cy="182" r="3" fill="#FFD93D"/></g><g fill="#fff" opacity=".85"><ellipse cx="110" cy="40" rx="34" ry="12"/><ellipse cx="460" cy="30" rx="42" ry="13"/></g>',
    trees: '<g fill="#245F3F"><path d="M40 150 l26 -80 l26 80 Z"/><path d="M110 156 l20 -60 l20 60 Z"/><path d="M470 152 l26 -86 l26 86 Z"/><path d="M540 158 l18 -54 l18 54 Z"/></g><g fill="#FFF7C2" opacity=".55"><circle cx="220" cy="60" r="3"/><circle cx="360" cy="90" r="2.5"/><circle cx="300" cy="40" r="2"/></g>',
    waves: '<path d="M0 132 q25 -10 50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0 t50 0" fill="none" stroke="#fff" stroke-width="3" opacity=".7"/><circle cx="500" cy="46" r="22" fill="#FFE08A"/><path d="M80 60 l8 -4 l8 4 M110 50 l6 -3 l6 3" stroke="#56657A" stroke-width="2" fill="none"/>',
    peaks: '<path d="M0 140 L90 50 L150 110 L240 30 L330 120 L420 46 L520 130 L600 70 V200 H0 Z" fill="#C7D8EE"/><path d="M80 60 L90 50 L100 60 Z M230 40 L240 30 L252 42 Z M410 56 L420 46 L432 58 Z" fill="#fff"/><g fill="#fff"><circle cx="70" cy="30" r="2.5"/><circle cx="200" cy="80" r="2"/><circle cx="350" cy="40" r="2.5"/><circle cx="520" cy="70" r="2"/></g>',
    castle: '<path d="M380 160 V70 h20 v-14 h12 v14 h16 v-14 h12 v14 h16 v-14 h12 v14 h20 V160 Z" fill="#1E1736"/><path d="M430 160 v-30 a14 14 0 0 1 28 0 v30 Z" fill="#F7C844" opacity=".6"/><g fill="#FFE9A8"><circle cx="60" cy="30" r="2"/><circle cx="160" cy="60" r="1.5"/><circle cx="260" cy="24" r="2"/><circle cx="520" cy="40" r="1.5"/></g><circle cx="120" cy="44" r="16" fill="#F3EBD2" opacity=".9"/>',
  }[s.deco];
  return svg(`<svg class="rpg-scene" viewBox="0 0 600 200" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
    <defs><linearGradient id="sk${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${s.sky[0]}"/><stop offset="1" stop-color="${s.sky[1]}"/></linearGradient></defs>
    <rect width="600" height="200" fill="url(#sk${id})"/>
    <path d="M0 150 C100 110 180 130 260 120 C360 108 460 136 600 112 V200 H0 Z" fill="${s.far}"/>
    ${deco}
    <path d="M0 170 C120 156 220 168 320 160 C420 152 500 168 600 158 V200 H0 Z" fill="${s.near}"/>
  </svg>`);
}

/** ひかりの キー（章のごほうび） */
export function keyArt(color = '#FFD93D', size = 40) {
  return svg(`<svg class="rpg-key" viewBox="0 0 40 40" width="${size}" height="${size}" aria-hidden="true">
    <rect x="6" y="8" width="28" height="26" rx="7" fill="${color}" stroke="rgba(0,0,0,.25)" stroke-width="2"/>
    <rect x="10" y="10" width="20" height="18" rx="5" fill="#fff" opacity=".45"/>
    <path d="M20 2 l2 4 l4 1 l-4 1 l-2 4 l-2 -4 l-4 -1 l4 -1 Z" fill="#fff"/>
  </svg>`);
}

/** アイテムの絵 */
export function itemArt(kind, size = 26) {
  const m = kind === 'heal'
    ? '<circle cx="14" cy="16" r="9" fill="#FF6B6B"/><circle cx="11" cy="13" r="2.5" fill="#fff" opacity=".6"/><path d="M14 7 C14 3 18 2 21 3 C19 6 17 7 14 7 Z" fill="#5CC46A"/>'
    : '<path d="M14 3 L24 7 V14 C24 20 19 24 14 26 C9 24 4 20 4 14 V7 Z" fill="#5BC0EB" stroke="#2E7FB0" stroke-width="2"/><path d="M14 8 V21 M9 13 H19" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/>';
  return svg(`<svg class="rpg-item-ic" viewBox="0 0 28 28" width="${size}" height="${size}" aria-hidden="true">${m}</svg>`);
}

export const KEY_COLORS = ['#7BD389', '#3FA34D', '#5BC0EB', '#E8F4FF', '#FFD93D'];
