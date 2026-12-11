// モードごとの「アプリアイコン」風イラスト（オリジナル・インライン SVG）。
// 角丸の色つき台紙に、白とアクセント色の図形をのせる。art('rpg', 56)
import { svg } from './dom.js';

let seq = 0;
const W = '#FFFFFF';
const INK = 'rgba(0,0,0,.16)';

/* id → [上の色, 下の色, 中身(SVG)] 。中身は 64×64 の座標 */
const ART = {
  practice: ['#3DD6A8', '#14A37F', `
    <rect x="13" y="25" width="38" height="27" rx="7" fill="${INK}"/>
    <rect x="13" y="22" width="38" height="27" rx="7" fill="${W}"/>
    <rect x="18" y="27" width="28" height="17" rx="4" fill="#E6FBF4"/>
    <text x="32" y="41" text-anchor="middle" font-size="15" font-weight="900" fill="#0F8E6D" font-family="system-ui,sans-serif">A</text>
    <path d="M32 22c0-6 0-9 0-12" stroke="#0B7A5C" stroke-width="3" stroke-linecap="round" fill="none"/>
    <path d="M32 13c-5-6-12-5-13-1 5 4 10 3 13 1z" fill="#B8F5DF"/><path d="M32 12c4-6 11-5 12-1-4 4-9 3-12 1z" fill="#E6FFF5"/>`],
  timeattack: ['#FF9A4D', '#F2552A', `
    <rect x="28" y="9" width="8" height="6" rx="2" fill="${W}"/>
    <circle cx="32" cy="36" r="19" fill="${INK}"/>
    <circle cx="32" cy="34" r="19" fill="${W}"/>
    <circle cx="32" cy="34" r="14" fill="#FFF1E6"/>
    <path d="M32 34V23" stroke="#F2552A" stroke-width="4" stroke-linecap="round"/>
    <path d="M32 34l7 5" stroke="#3B2A22" stroke-width="3.4" stroke-linecap="round"/>
    <circle cx="32" cy="34" r="3" fill="#3B2A22"/>
    <path d="M46 16l4-4" stroke="${W}" stroke-width="4" stroke-linecap="round"/>`],
  falling: ['#9B7CFF', '#5B3FE0', `
    <path d="M18 8v8M18 20v3M46 4v6" stroke="rgba(255,255,255,.55)" stroke-width="3" stroke-linecap="round"/>
    <rect x="10" y="26" width="17" height="17" rx="5" fill="${W}" transform="rotate(-10 18 34)"/>
    <text x="18" y="39.5" text-anchor="middle" font-size="11" font-weight="900" fill="#5B3FE0" font-family="system-ui,sans-serif" transform="rotate(-10 18 34)">あ</text>
    <rect x="37" y="14" width="17" height="17" rx="5" fill="#FFE27A" transform="rotate(12 45 22)"/>
    <text x="45" y="27" text-anchor="middle" font-size="11" font-weight="900" fill="#5B3FE0" font-family="system-ui,sans-serif" transform="rotate(12 45 22)">K</text>
    <rect x="12" y="50" width="40" height="6" rx="3" fill="rgba(255,255,255,.85)"/>
    <path d="M44 36l4 6 6-2-5 6" stroke="#FFE27A" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`],
  weak: ['#FF7A7A', '#E0434F', `
    <circle cx="30" cy="35" r="19" fill="${W}"/>
    <circle cx="30" cy="35" r="13" fill="#FF8A8A"/>
    <circle cx="30" cy="35" r="7.5" fill="${W}"/>
    <circle cx="30" cy="35" r="3.2" fill="#E0434F"/>
    <path d="M31 34L50 15" stroke="#3B2A22" stroke-width="3.4" stroke-linecap="round"/>
    <path d="M45 12l8-2-2 8z" fill="#FFD23F" stroke="#3B2A22" stroke-width="2" stroke-linejoin="round"/>`],
  lesson: ['#FFC94D', '#F29A0A', `
    <path d="M10 20c8-3 15-3 22 2v28c-7-5-14-5-22-2z" fill="${W}"/>
    <path d="M54 20c-8-3-15-3-22 2v28c7-5 14-5 22-2z" fill="#FFF5DA"/>
    <path d="M15 28c4-1 8-1 12 1M15 34c4-1 8-1 12 1M37 29c4-2 8-2 12-1M37 35c4-2 8-2 12-1" stroke="#F2B233" stroke-width="2.4" stroke-linecap="round"/>
    <path d="M44 6l2.4 5 5.4.6-4 3.6 1.2 5.3-5-2.8-4.8 2.8 1-5.3-4-3.6 5.4-.6z" fill="${W}" stroke="#D97F00" stroke-width="1.6" stroke-linejoin="round"/>`],
  battle: ['#FF6FAE', '#D6337F', `
    <circle cx="19" cy="28" r="10" fill="${W}"/><circle cx="45" cy="28" r="10" fill="#FFE1EF"/>
    <circle cx="16" cy="27" r="1.8" fill="#3B2A22"/><circle cx="22" cy="27" r="1.8" fill="#3B2A22"/>
    <circle cx="42" cy="27" r="1.8" fill="#3B2A22"/><circle cx="48" cy="27" r="1.8" fill="#3B2A22"/>
    <path d="M10 52c1-8 5-11 9-11s8 3 9 11zM36 52c1-8 5-11 9-11s8 3 9 11z" fill="rgba(255,255,255,.85)"/>
    <path d="M34 8l-6 12h6l-4 10 10-14h-6l4-8z" fill="#FFE27A" stroke="#B3215F" stroke-width="1.6" stroke-linejoin="round"/>`],
  rpg: ['#8E6BFF', '#4B2BC2', `
    <path d="M14 18l14 4v14c0 9-6 14-14 17-8-3-14-8-14-17V22z" transform="translate(6 0)" fill="${W}"/>
    <path d="M20 26l8 2.5v8c0 5-3.5 8-8 10-4.5-2-8-5-8-10v-8z" fill="#FFD23F"/>
    <path d="M52 8l3 3-19 21-4-1-1-4z" fill="#E8F0FF" stroke="#2E1A80" stroke-width="1.8" stroke-linejoin="round"/>
    <path d="M30 26l8 8M28 36l4-4" stroke="#FFB020" stroke-width="4" stroke-linecap="round"/>
    <circle cx="27" cy="38" r="3" fill="#FFB020"/>`],
  shiritori: ['#43D18A', '#159E5B', `
    <path d="M18 34h28" stroke="rgba(255,255,255,.6)" stroke-width="5" stroke-linecap="round"/>
    <circle cx="14" cy="34" r="9" fill="${W}"/><circle cx="32" cy="34" r="9" fill="#FFE27A"/><circle cx="50" cy="34" r="9" fill="${W}"/>
    <text x="14" y="38.5" text-anchor="middle" font-size="11" font-weight="900" fill="#159E5B" font-family="system-ui,sans-serif">り</text>
    <text x="32" y="38.5" text-anchor="middle" font-size="11" font-weight="900" fill="#8A5A00" font-family="system-ui,sans-serif">す</text>
    <text x="50" y="38.5" text-anchor="middle" font-size="11" font-weight="900" fill="#159E5B" font-family="system-ui,sans-serif">か</text>
    <path d="M22 16q10-8 20 0" stroke="${W}" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M40 11l3 5-6 1" stroke="${W}" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`],
  listen: ['#3CC8E0', '#0B8FB3', `
    <path d="M14 38v-6a18 18 0 0 1 36 0v6" stroke="${W}" stroke-width="5" fill="none" stroke-linecap="round"/>
    <rect x="9" y="34" width="12" height="18" rx="5" fill="${W}"/><rect x="43" y="34" width="12" height="18" rx="5" fill="${W}"/>
    <rect x="12" y="38" width="6" height="10" rx="3" fill="#FFD23F"/><rect x="46" y="38" width="6" height="10" rx="3" fill="#FFD23F"/>
    <path d="M28 26q4 4 0 8M33 23q7 7 0 14" stroke="rgba(255,255,255,.8)" stroke-width="2.6" fill="none" stroke-linecap="round"/>`],
  daily: ['#FFB84D', '#F07D1A', `
    <rect x="11" y="15" width="42" height="38" rx="8" fill="${W}"/>
    <rect x="11" y="15" width="42" height="11" rx="5" fill="#FF6B3D"/>
    <rect x="19" y="10" width="4" height="10" rx="2" fill="#3B2A22"/><rect x="41" y="10" width="4" height="10" rx="2" fill="#3B2A22"/>
    <path d="M32 29l3 6 6.5.8-4.8 4.4 1.3 6.4-6-3.4-6 3.4 1.3-6.4-4.8-4.4 6.5-.8z" fill="#FFC23D" stroke="#E08A00" stroke-width="1.4" stroke-linejoin="round"/>`],
  mywords: ['#FFA45C', '#E0702F', `
    <rect x="13" y="10" width="32" height="44" rx="6" fill="${W}"/>
    <rect x="13" y="10" width="7" height="44" rx="3" fill="#FFD7B8"/>
    <path d="M25 22h14M25 29h14M25 36h9" stroke="#F0A070" stroke-width="2.6" stroke-linecap="round"/>
    <path d="M50 22l5 5-16 16-7 2 2-7z" fill="#FFE27A" stroke="#8A4A12" stroke-width="1.8" stroke-linejoin="round"/>`],
  romajitable: ['#6C8CFF', '#3755D8', `
    <rect x="9" y="12" width="46" height="40" rx="7" fill="${W}"/>
    <path d="M9 25h46M9 38h46M24 12v40M40 12v40" stroke="#C9D5FF" stroke-width="2"/>
    <text x="16.5" y="22" text-anchor="middle" font-size="8.5" font-weight="900" fill="#3755D8" font-family="system-ui,sans-serif">a</text>
    <text x="32" y="22" text-anchor="middle" font-size="8.5" font-weight="900" fill="#3755D8" font-family="system-ui,sans-serif">i</text>
    <text x="47.5" y="22" text-anchor="middle" font-size="8.5" font-weight="900" fill="#3755D8" font-family="system-ui,sans-serif">u</text>
    <rect x="25.5" y="26.5" width="13" height="10" rx="3" fill="#FFD23F"/>
    <text x="32" y="34.5" text-anchor="middle" font-size="8.5" font-weight="900" fill="#3B2A22" font-family="system-ui,sans-serif">ka</text>`],
  calendar: ['#FF7FA8', '#E04880', `
    <rect x="11" y="14" width="42" height="40" rx="8" fill="${W}"/>
    <rect x="11" y="14" width="42" height="10" rx="5" fill="#FFD0E0"/>
    <g fill="#FFC2D7"><circle cx="20" cy="32" r="3"/><circle cx="32" cy="32" r="3"/><circle cx="20" cy="44" r="3"/></g>
    <circle cx="44" cy="32" r="4.4" fill="#E04880"/><circle cx="32" cy="44" r="4.4" fill="#E04880"/><circle cx="44" cy="44" r="4.4" fill="#E04880"/>
    <path d="M41.5 32l2 2 3-3.6" stroke="${W}" stroke-width="1.8" fill="none" stroke-linecap="round"/>`],
  growth: ['#34D399', '#0E9F84', `
    <rect x="12" y="38" width="9" height="14" rx="3" fill="rgba(255,255,255,.7)"/>
    <rect x="27" y="30" width="9" height="22" rx="3" fill="rgba(255,255,255,.85)"/>
    <rect x="42" y="20" width="9" height="32" rx="3" fill="${W}"/>
    <path d="M10 30l12-8 9 4 17-14" stroke="#FFE27A" stroke-width="3.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M42 11h7v7" stroke="#FFE27A" stroke-width="3.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`],
  collection: ['#FFC83D', '#E89A00', `
    <path d="M20 12h24v12a12 12 0 0 1-24 0z" fill="${W}"/>
    <path d="M20 16h-6a6 6 0 0 0 7 8M44 16h6a6 6 0 0 1-7 8" stroke="${W}" stroke-width="3" fill="none"/>
    <rect x="29" y="35" width="6" height="8" fill="${W}"/><rect x="21" y="43" width="22" height="8" rx="3" fill="${W}"/>
    <path d="M32 17l1.8 3.7 4 .5-3 2.7.8 4-3.6-2-3.6 2 .8-4-3-2.7 4-.5z" fill="#FFC83D"/>`],
  ranking: ['#5B8DFF', '#2F5BD8', `
    <rect x="23" y="22" width="18" height="30" rx="3" fill="${W}"/>
    <rect x="7" y="32" width="16" height="20" rx="3" fill="rgba(255,255,255,.8)"/>
    <rect x="41" y="38" width="16" height="14" rx="3" fill="rgba(255,255,255,.65)"/>
    <text x="32" y="38" text-anchor="middle" font-size="12" font-weight="900" fill="#2F5BD8" font-family="system-ui,sans-serif">1</text>
    <path d="M32 6l2.4 4.8 5.3.7-3.9 3.6 1 5.2-4.8-2.6-4.8 2.6 1-5.2-3.9-3.6 5.3-.7z" fill="#FFD23F"/>`],
  titles: ['#FF9F43', '#E8590C', `
    <path d="M22 8h8l4 14h-8zM42 8h-8l-4 14h8z" fill="#FFE1C7"/>
    <circle cx="32" cy="38" r="15" fill="${W}"/><circle cx="32" cy="38" r="10.5" fill="#FFC83D"/>
    <path d="M32 31.5l2 4 4.4.6-3.2 3 .8 4.4-4-2.2-4 2.2.8-4.4-3.2-3 4.4-.6z" fill="${W}"/>`],
  dressup: ['#F78FD0', '#C94FB0', `
    <path d="M16 46l16-34 16 34z" fill="#3F2A8C"/>
    <path d="M10 46h44c0 4-4 7-9 7H19c-5 0-9-3-9-7z" fill="#5B3FC4"/>
    <circle cx="30" cy="26" r="2.4" fill="#FFE27A"/><circle cx="37" cy="36" r="2" fill="#FFE27A"/><circle cx="27" cy="39" r="1.6" fill="#FFE27A"/>
    <path d="M47 14l1.6 3.4 3.6.4-2.7 2.4.8 3.6-3.3-1.9-3.3 1.9.8-3.6-2.7-2.4 3.6-.4z" fill="${W}"/>`],
  account: ['#7C8CFF', '#4B5BD6', `
    <circle cx="32" cy="25" r="10" fill="${W}"/>
    <path d="M13 52c2-10 10-15 19-15s17 5 19 15z" fill="${W}"/>
    <circle cx="47" cy="44" r="8" fill="#FFD23F"/><path d="M43.5 44l2.5 2.5 4.5-5" stroke="#3B2A22" stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`],
  classes: ['#3FB98A', '#1F7F5C', `
    <rect x="8" y="12" width="48" height="30" rx="5" fill="#1E4D3A"/>
    <rect x="8" y="12" width="48" height="30" rx="5" fill="none" stroke="#E7C08A" stroke-width="3"/>
    <path d="M16 22h16M16 29h22" stroke="${W}" stroke-width="2.6" stroke-linecap="round"/>
    <circle cx="20" cy="51" r="5" fill="${W}"/><circle cx="32" cy="51" r="5" fill="#FFE27A"/><circle cx="44" cy="51" r="5" fill="${W}"/>`],
  settings: ['#8A9AB8', '#55627E', `
    <path d="M32 10l4 1 1 6 5 3 6-2 3 4-4 5v6l4 5-3 4-6-2-5 3-1 6-4 1-4-1-1-6-5-3-6 2-3-4 4-5v-6l-4-5 3-4 6 2 5-3 1-6z" fill="${W}"/>
    <circle cx="32" cy="32" r="8" fill="#55627E"/><circle cx="32" cy="32" r="4" fill="#FFD23F"/>`],
  grade: ['#2EC4B6', '#13897F', `
    <path d="M32 12L6 24l26 12 26-12z" fill="${W}"/>
    <path d="M16 29v10c0 4 7 8 16 8s16-4 16-8V29l-16 7z" fill="rgba(255,255,255,.8)"/>
    <path d="M54 25v14" stroke="#FFD23F" stroke-width="3" stroke-linecap="round"/><circle cx="54" cy="41" r="3.4" fill="#FFD23F"/>`],
  classrank: ['#FF8A5B', '#D9503A', `
    <path d="M14 8v46" stroke="${W}" stroke-width="4" stroke-linecap="round"/>
    <path d="M16 10h30l-6 8 6 8H16z" fill="${W}"/>
    <circle cx="40" cy="44" r="5" fill="#FFE27A"/><circle cx="51" cy="44" r="5" fill="rgba(255,255,255,.85)"/><circle cx="29" cy="44" r="5" fill="rgba(255,255,255,.85)"/>`],
};

export const ART_IDS = Object.keys(ART);

/** 色の組（タイルの背景などに使う）: [上, 下] */
export function artColors(id) { const a = ART[id] || ART.practice; return [a[0], a[1]]; }

export function art(id, size = 56) {
  const a = ART[id] || ART.practice;
  const g = 'ag' + (++seq);
  return svg(`<svg class="art art-${id}" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
    <defs><linearGradient id="${g}" x1="0" y1="0" x2=".4" y2="1"><stop offset="0" stop-color="${a[0]}"/><stop offset="1" stop-color="${a[1]}"/></linearGradient></defs>
    <rect class="art-bg" width="64" height="64" rx="18" fill="url(#${g})"/>
    <rect class="art-shine" x="3" y="3" width="58" height="29" rx="15" fill="rgba(255,255,255,.12)"/>
    ${a[2]}
  </svg>`);
}
