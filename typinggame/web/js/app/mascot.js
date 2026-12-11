// オリジナルのマスコット「キーピー」：キーキャップの体に芽が生えた子。インライン SVG。
import { svg } from './dom.js';

export const AVATARS = [
  { body: '#FFB347', top: '#FFD08A', name: 'オレンジ' },
  { body: '#5BC0EB', top: '#A6DDF5', name: 'そら' },
  { body: '#7BD389', top: '#B5E8BC', name: 'みどり' },
  { body: '#F78FB3', top: '#FBC2D6', name: 'ピンク' },
  { body: '#B39DDB', top: '#D7CBEF', name: 'むらさき' },
  { body: '#FFD93D', top: '#FFEA94', name: 'きいろ' },
];

export const FACES = {
  happy: `<path d="M41 55 q4 -5 8 0" class="mk-eye-arc"/><path d="M71 55 q4 -5 8 0" class="mk-eye-arc"/>
          <path d="M53 66 q7 8 14 0" class="mk-mouth"/>`,
  idle: `<ellipse cx="45" cy="55" rx="4.2" ry="5.4" class="mk-eye"/><ellipse cx="75" cy="55" rx="4.2" ry="5.4" class="mk-eye"/>
         <circle cx="46.5" cy="53" r="1.5" fill="#fff"/><circle cx="76.5" cy="53" r="1.5" fill="#fff"/>
         <path d="M54 66 q6 6 12 0" class="mk-mouth"/>`,
  wow: `<ellipse cx="45" cy="54" rx="5" ry="6.4" class="mk-eye"/><ellipse cx="75" cy="54" rx="5" ry="6.4" class="mk-eye"/>
        <circle cx="47" cy="52" r="1.8" fill="#fff"/><circle cx="77" cy="52" r="1.8" fill="#fff"/>
        <ellipse cx="60" cy="69" rx="4.5" ry="5" class="mk-mouth-fill"/>`,
  sad: `<path d="M41 57 q4 -4 8 -1" class="mk-eye-arc"/><path d="M71 56 q4 -3 8 1" class="mk-eye-arc"/>
        <path d="M54 70 q6 -5 12 0" class="mk-mouth"/>`,
  wink: `<path d="M41 55 q4 -5 8 0" class="mk-eye-arc"/><ellipse cx="75" cy="55" rx="4.2" ry="5.4" class="mk-eye"/>
         <circle cx="76.5" cy="53" r="1.5" fill="#fff"/><path d="M53 66 q7 8 14 0" class="mk-mouth"/>`,
};

/**
 * mascot({ avatar: 0..5, face: 'idle'|'happy'|'wow'|'sad'|'wink', size: px, label })
 */
export function mascot({ avatar = 0, face = 'idle', size = 96, label = '' } = {}) {
  const a = AVATARS[avatar % AVATARS.length] || AVATARS[0];
  const el = svg(`
  <svg class="mascot" viewBox="0 0 120 120" width="${size}" height="${size}" ${label ? 'role="img"' : 'aria-hidden="true"'}>
    ${label ? '<title></title>' : ''}
    <g class="mk-sprout">
      <path d="M60 26 C60 18 60 14 60 10" stroke="#3FA34D" stroke-width="4" stroke-linecap="round" fill="none"/>
      <path d="M60 14 C52 4 40 6 38 12 C46 18 55 17 60 14 Z" fill="#5CC46A"/>
      <path d="M60 12 C67 2 79 4 81 10 C74 16 65 15 60 12 Z" fill="#7BD389"/>
    </g>
    <ellipse cx="60" cy="110" rx="34" ry="5" class="mk-shadow"/>
    <g class="mk-body">
      <rect x="40" y="96" width="12" height="11" rx="5" fill="${a.body}" class="mk-foot"/>
      <rect x="68" y="96" width="12" height="11" rx="5" fill="${a.body}" class="mk-foot"/>
      <rect x="18" y="26" width="84" height="76" rx="22" fill="${a.body}"/>
      <rect x="18" y="26" width="84" height="76" rx="22" fill="none" class="mk-edge"/>
      <rect x="26" y="30" width="68" height="58" rx="17" fill="${a.top}"/>
      <ellipse cx="36" cy="68" rx="6" ry="3.6" class="mk-blush"/>
      <ellipse cx="84" cy="68" rx="6" ry="3.6" class="mk-blush"/>
      <g class="mk-face">${FACES[face] || FACES.idle}</g>
    </g>
  </svg>`);
  if (label) el.querySelector('title').textContent = label;
  return el;
}

/** 小さなアイコン（線画）。currentColor で塗る */
const ICONS = {
  leaf: '<path d="M5 19c0-8 6-14 15-14 0 9-6 15-14 15"/><path d="M5 19 13 11"/>',
  clock: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6"/>',
  drop: '<path d="M12 3v10M8 9l4 4 4-4"/><rect x="5" y="16" width="14" height="5" rx="2"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
  book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M8 7h7"/>',
  flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
  trophy: '<path d="M8 4h8v5a4 4 0 0 1-8 0zM8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4M12 13v4M8 21h8M9 17h6"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1-4 4-6 8-6s7 2 8 6"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>',
  sound: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16 8a5 5 0 0 1 0 8M18.5 5.5a8.5 8.5 0 0 1 0 13"/>',
  mute: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="m16 9 6 6M22 9l-6 6"/>',
  star: '<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  key: '<rect x="2" y="6" width="20" height="13" rx="3"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 15h10"/>',
  medal: '<circle cx="12" cy="15" r="6"/><path d="M8 3l2 6M16 3l-2 6M12 12v6M10 14l2-2"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  passkey: '<circle cx="8" cy="9" r="4"/><path d="M2 21c0-4 3-6 6-6 2 0 3 .5 4 1M15 11a3 3 0 1 1 3 3v6l-2 1-1-2 1-1-1-1 1-1z"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/>',
  check: '<path d="m5 12 5 5 9-10"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  heart: '<path d="M12 20s-7-4.5-9-9a5 5 0 0 1 9-3 5 5 0 0 1 9 3c-2 4.5-9 9-9 9z"/>',
  bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
  robot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01M9 17h6"/>',
  wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01"/>',
  sword: '<path d="M14.5 3H21v6.5L10 20.5 3.5 14z"/><path d="m6 12 6 6M3 21l3-3"/>',
  home: '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5h4v5"/>',
  game: '<rect x="2.5" y="7" width="19" height="11" rx="5.5"/><path d="M7.5 10.5v4M5.5 12.5h4"/><path d="M15.5 11.5h.01M18 13.5h.01"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M3 20h18"/>',
  chev: '<path d="m9 5 7 7-7 7"/>',
  chain: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
};

export function icon(name, size = 22, cls = '') {
  return svg(`<svg class="ico ${cls}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`);
}
