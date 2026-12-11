// キーピーの きせかえ・せいちょう。うった文字の合計（stats.keys）で アイテムが ふえ、キーピーが そだつ。
// お金・ガチャはなし。ぜんぶ インライン SVG（mascot.js と同じ 120×120 の座標）。
//
//   save.look = { color: '', hat: '', acc: '', bg: '' }   … '' はなし（color の '' はキャラの色）
//   対戦で送る形（lk）: 'color.hat.acc.bg.stage'（なしは '-'）。受けた側は decodeLook() で一覧にあるものだけ使う。
import { svg } from './dom.js';
import { get } from './store.js';
import { AVATARS, FACES, mascot } from './mascot.js';

/* ---------- そだち（5だん） ---------- */
export const STAGES = [
  { need: 0, kana: 'たね', normal: 'たね', scale: 0.84 },
  { need: 300, kana: 'ふたば', normal: 'ふたば', scale: 0.9 },
  { need: 2000, kana: 'わかば', normal: 'わかば', scale: 0.95 },
  { need: 8000, kana: 'つぼみ', normal: 'つぼみ', scale: 1 },
  { need: 25000, kana: 'はな', normal: 'はな', scale: 1 },
];
export function stageFor(keys) {
  let i = 0;
  STAGES.forEach((s, j) => { if (keys >= s.need) i = j; });
  return i + 1; // 1..5
}

/* ---------- アイテム ---------- */
// slot: color | hat | acc | bg、need: ひつような うちこみ数
export const SLOTS = [
  { id: 'color', kana: 'いろ', normal: '色' },
  { id: 'hat', kana: 'ぼうし', normal: '帽子' },
  { id: 'acc', kana: 'アクセサリー', normal: 'アクセサリー' },
  { id: 'bg', kana: 'はいけい', normal: '背景' },
];

export const ITEMS = [
  // いろ
  { id: 'mint', slot: 'color', need: 150, kana: 'ミント', normal: 'ミント', body: '#5ED6C3', top: '#B4EEE5' },
  { id: 'choco', slot: 'color', need: 1500, kana: 'チョコ', normal: 'チョコ', body: '#A87554', top: '#D7B39A' },
  { id: 'coral', slot: 'color', need: 800, kana: 'さんご', normal: 'さんご', body: '#FF7F6E', top: '#FFC0B5' },
  { id: 'night', slot: 'color', need: 2500, kana: 'よぞら', normal: '夜空', body: '#5868D8', top: '#A3ACF0' },
  { id: 'snow', slot: 'color', need: 5000, kana: 'ゆき', normal: '雪', body: '#DCE6F2', top: '#FFFFFF' },
  { id: 'gold', slot: 'color', need: 12000, kana: 'きんいろ', normal: '金色', body: '#F2B705', top: '#FFE27A' },
  { id: 'rainbow', slot: 'color', need: 30000, kana: 'にじいろ', normal: '虹色', body: 'rainbow', top: '#FFFFFF' },
  // ぼうし
  { id: 'cap', slot: 'hat', need: 60, kana: 'キャップ', normal: 'キャップ', lift: 9, top: 13 },
  { id: 'ribbon', slot: 'hat', need: 200, kana: 'リボン', normal: 'リボン', lift: 0, top: 18 },
  { id: 'party', slot: 'hat', need: 600, kana: 'パーティーぼう', normal: 'パーティー帽', lift: 24, top: -4 },
  { id: 'beret', slot: 'hat', need: 1000, kana: 'ベレーぼう', normal: 'ベレー帽', lift: 7, top: 16 },
  { id: 'flower', slot: 'hat', need: 2000, kana: 'はなかんむり', normal: '花かんむり', lift: 0, top: 20 },
  { id: 'chef', slot: 'hat', need: 4000, kana: 'コックぼう', normal: 'コック帽', lift: 26, top: -7 },
  { id: 'wizard', slot: 'hat', need: 8000, kana: 'まほうの ぼうし', normal: '魔法の帽子', lift: 30, top: -7 },
  { id: 'crown', slot: 'hat', need: 20000, kana: 'おうかん', normal: '王冠', lift: 14, top: 7 },
  // アクセサリー
  { id: 'glasses', slot: 'acc', need: 120, kana: 'まるめがね', normal: '丸めがね' },
  { id: 'bowtie', slot: 'acc', need: 400, kana: 'ちょうネクタイ', normal: '蝶ネクタイ' },
  { id: 'star', slot: 'acc', need: 500, kana: 'ほっぺの ほし', normal: 'ほっぺの星' },
  { id: 'scarf', slot: 'acc', need: 1200, kana: 'マフラー', normal: 'マフラー' },
  { id: 'phones', slot: 'acc', need: 3000, kana: 'ヘッドホン', normal: 'ヘッドホン' },
  { id: 'shades', slot: 'acc', need: 6000, kana: 'サングラス', normal: 'サングラス' },
  { id: 'cape', slot: 'acc', need: 15000, kana: 'ヒーローの マント', normal: 'ヒーローのマント', back: true },
  // はいけい
  { id: 'sky', slot: 'bg', need: 80, kana: 'あおぞら', normal: '青空' },
  { id: 'grass', slot: 'bg', need: 700, kana: 'くさはら', normal: '草原' },
  { id: 'sunset', slot: 'bg', need: 1800, kana: 'ゆうやけ', normal: '夕焼け' },
  { id: 'sea', slot: 'bg', need: 3500, kana: 'うみ', normal: '海' },
  { id: 'sakura', slot: 'bg', need: 7000, kana: 'さくら', normal: '桜' },
  { id: 'stars', slot: 'bg', need: 15000, kana: 'ほしぞら', normal: '星空' },
  { id: 'galaxy', slot: 'bg', need: 50000, kana: 'ぎんが', normal: '銀河' },
];
const BY_ID = new Map(ITEMS.map(x => [x.id, x]));
export const itemById = (id) => BY_ID.get(id) || null;

/* ---------- セーブ ---------- */
export function savedLook(s = get()) {
  const l = s.look && typeof s.look === 'object' && !Array.isArray(s.look) ? s.look : {};
  const keys = Math.max(0, Number(s.stats?.keys) || 0);
  const out = { color: '', hat: '', acc: '', bg: '' };
  for (const sl of SLOTS) {
    const it = itemById(l[sl.id]);
    if (it && it.slot === sl.id && it.need <= keys) out[sl.id] = it.id; // まだの物は つけない
  }
  out.stage = stageFor(keys);
  return out;
}

export const isUnlocked = (it, keys) => it.need <= keys;

/** 2 回の うちこみ数の あいだで ふえた アイテム */
export function newlyUnlocked(before, after) {
  return ITEMS.filter(it => it.need > before && it.need <= after);
}

const LOOK_RE = /^[a-z0-9-]{1,10}(\.[a-z0-9-]{1,10}){4}$/;
export function encodeLook(l) {
  if (!l) return undefined;
  return [l.color || '-', l.hat || '-', l.acc || '-', l.bg || '-', String(Math.max(1, Math.min(5, l.stage | 0 || 2)))].join('.');
}
export function isLookCode(v) { return typeof v === 'string' && v.length <= 60 && LOOK_RE.test(v); }
export function decodeLook(v) {
  if (!isLookCode(v)) return null;
  const [color, hat, acc, bg, st] = v.split('.');
  const pick = (id, slot) => { const it = itemById(id); return it && it.slot === slot ? id : ''; };
  return { color: pick(color, 'color'), hat: pick(hat, 'hat'), acc: pick(acc, 'acc'), bg: pick(bg, 'bg'), stage: Math.max(1, Math.min(5, Number(st) || 2)) };
}

/* ---------- 絵 ---------- */
let uid = 0;

function sprout(stage) {
  const leafL = (s) => `<path d="M60 ${14 + (1 - s) * 8} C${60 - 8 * s} ${4 + (1 - s) * 8} ${60 - 20 * s} ${6 + (1 - s) * 8} ${60 - 22 * s} ${12 + (1 - s) * 6} C${60 - 14 * s} ${18 + (1 - s) * 4} ${60 - 5 * s} ${17 + (1 - s) * 4} 60 ${14 + (1 - s) * 8} Z" fill="#5CC46A"/>`;
  const leafR = (s) => `<path d="M60 ${12 + (1 - s) * 8} C${60 + 7 * s} ${2 + (1 - s) * 8} ${60 + 19 * s} ${4 + (1 - s) * 8} ${60 + 21 * s} ${10 + (1 - s) * 6} C${60 + 14 * s} ${16 + (1 - s) * 4} ${60 + 5 * s} ${15 + (1 - s) * 4} 60 ${12 + (1 - s) * 8} Z" fill="#7BD389"/>`;
  if (stage <= 1) {
    return `<path d="M60 26 C60 23 60 21 60 19" stroke="#3FA34D" stroke-width="3.5" stroke-linecap="round" fill="none"/>
      <ellipse cx="54.5" cy="19" rx="5.5" ry="3" fill="#5CC46A" transform="rotate(-20 54.5 19)"/>
      <ellipse cx="65.5" cy="18" rx="5.5" ry="3" fill="#7BD389" transform="rotate(20 65.5 18)"/>`;
  }
  if (stage === 2) {
    return `<path d="M60 26 C60 18 60 14 60 10" stroke="#3FA34D" stroke-width="4" stroke-linecap="round" fill="none"/>${leafL(1)}${leafR(1)}`;
  }
  // 3 以上：のびた くき＋ はっぱ 3まい
  let top = '';
  if (stage === 4) top = `<path d="M60 -6 C53 -1 53 6 60 8 C67 6 67 -1 60 -6 Z" fill="#FF8FB8"/><path d="M60 -2 C57 1 57 5 60 7" stroke="#E5578C" stroke-width="1.6" fill="none"/>`;
  if (stage >= 5) {
    top = [0, 72, 144, 216, 288].map(a => `<ellipse cx="60" cy="-4" rx="5.2" ry="7.5" fill="#FF9EC4" transform="rotate(${a} 60 3)"/>`).join('') +
      '<circle cx="60" cy="3" r="4.6" fill="#FFD93D"/><circle cx="58.6" cy="1.8" r="1.3" fill="#fff" opacity=".8"/>';
  }
  return `<path d="M60 26 C60 16 61 8 60 4" stroke="#3FA34D" stroke-width="4" stroke-linecap="round" fill="none"/>
    <path d="M60 20 C52 12 42 14 40 20 C47 25 55 24 60 20 Z" fill="#5CC46A"/>
    <path d="M60 14 C68 5 79 7 82 13 C75 19 66 18 60 14 Z" fill="#7BD389"/>
    ${stage >= 3 ? '<path d="M60 9 C55 3 48 4 46 8 C51 12 56 12 60 9 Z" fill="#8EDC97"/>' : ''}${top}`;
}

function background(id, u) {
  const clip = `clip-path="url(#kc${u})"`;
  const defs = `<clipPath id="kc${u}"><circle cx="60" cy="60" r="59"/></clipPath>`;
  switch (id) {
    case 'sky': return `${defs}<g ${clip}><rect width="120" height="120" fill="#CDEBFF"/><ellipse cx="24" cy="30" rx="14" ry="6" fill="#fff"/><ellipse cx="34" cy="27" rx="9" ry="6" fill="#fff"/><ellipse cx="96" cy="44" rx="12" ry="5" fill="#fff" opacity=".9"/></g>`;
    case 'grass': return `${defs}<g ${clip}><rect width="120" height="120" fill="#E6F8D8"/><path d="M0 92 Q30 78 60 90 T120 86 V120 H0Z" fill="#9BDB7C"/><path d="M0 104 Q40 94 80 104 T120 100 V120 H0Z" fill="#7BC95E"/><circle cx="20" cy="96" r="2.4" fill="#FFD93D"/><circle cx="100" cy="94" r="2.4" fill="#FF9EC4"/></g>`;
    case 'sunset': return `<defs><linearGradient id="kg${u}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFB36B"/><stop offset="1" stop-color="#FF7AA8"/></linearGradient></defs>${defs}<g ${clip}><rect width="120" height="120" fill="url(#kg${u})"/><circle cx="92" cy="34" r="14" fill="#FFE27A" opacity=".9"/><path d="M0 100 Q60 88 120 100 V120 H0Z" fill="#B85A8C" opacity=".5"/></g>`;
    case 'sea': return `<defs><linearGradient id="kg${u}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#BDEBFF"/><stop offset="1" stop-color="#4FB3E8"/></linearGradient></defs>${defs}<g ${clip}><rect width="120" height="120" fill="url(#kg${u})"/><path d="M0 70 q10 -5 20 0 t20 0 t20 0 t20 0 t20 0 t20 0" stroke="#fff" stroke-width="2.4" fill="none" opacity=".8"/><path d="M0 86 q10 -5 20 0 t20 0 t20 0 t20 0 t20 0 t20 0" stroke="#fff" stroke-width="2" fill="none" opacity=".6"/><circle cx="18" cy="40" r="2" fill="#fff"/><circle cx="24" cy="32" r="1.4" fill="#fff"/></g>`;
    case 'sakura': return `${defs}<g ${clip}><rect width="120" height="120" fill="#FFE6EF"/>${[[16, 24], [98, 18], [104, 70], [12, 80], [30, 108], [86, 104]].map(([x, y], i) => `<g transform="translate(${x} ${y}) rotate(${i * 40})">${[0, 72, 144, 216, 288].map(a => `<ellipse cx="0" cy="-3.6" rx="2.4" ry="3.6" fill="#FFB0CB" transform="rotate(${a})"/>`).join('')}<circle r="1.3" fill="#FF7FA8"/></g>`).join('')}</g>`;
    case 'stars': return `${defs}<g ${clip}><rect width="120" height="120" fill="#202A5C"/><path d="M94 18 a11 11 0 1 0 8 18 a9 9 0 1 1 -8 -18Z" fill="#FFE27A"/>${[[18, 22], [36, 12], [14, 60], [104, 60], [26, 96], [100, 98], [62, 8]].map(([x, y], i) => `<circle cx="${x}" cy="${y}" r="${i % 2 ? 1.2 : 1.8}" fill="#fff"/>`).join('')}</g>`;
    case 'galaxy': return `<defs><radialGradient id="kg${u}" cx=".5" cy=".45" r=".7"><stop offset="0" stop-color="#7A5CFF"/><stop offset=".6" stop-color="#2B1B6B"/><stop offset="1" stop-color="#120B33"/></radialGradient></defs>${defs}<g ${clip}><rect width="120" height="120" fill="url(#kg${u})"/><ellipse cx="60" cy="62" rx="58" ry="14" fill="none" stroke="#FF8FE0" stroke-width="2" opacity=".55" transform="rotate(-18 60 62)"/>${[[16, 24], [40, 10], [100, 20], [108, 82], [14, 88], [70, 112], [88, 48]].map(([x, y], i) => `<path d="M${x} ${y - 3} L${x + 1} ${y - 1} L${x + 3} ${y} L${x + 1} ${y + 1} L${x} ${y + 3} L${x - 1} ${y + 1} L${x - 3} ${y} L${x - 1} ${y - 1}Z" fill="${i % 2 ? '#FFE27A' : '#fff'}"/>`).join('')}</g>`;
    default: return '';
  }
}

function hat(id) {
  switch (id) {
    case 'cap': return `<path d="M30 33 C30 13 90 13 90 33 Z" fill="#E94B3C"/><path d="M60 13 C54 20 54 28 56 33" stroke="#C83A2D" stroke-width="2" fill="none"/><rect x="84" y="29" width="26" height="6" rx="3" fill="#C83A2D"/><circle cx="60" cy="14" r="3" fill="#C83A2D"/>`;
    case 'ribbon': return `<g transform="translate(84 28) rotate(18)"><path d="M0 0 L-15 -9 L-15 9Z" fill="#FF6FA5"/><path d="M0 0 L15 -9 L15 9Z" fill="#FF6FA5"/><circle r="4.4" fill="#E64C88"/></g>`;
    case 'party': return `<g transform="rotate(-8 60 30)"><path d="M44 32 L60 2 L76 32Z" fill="#7A5CFF"/><path d="M48 25 L72 25 M52 17 L68 17 M56 10 L64 10" stroke="#FFD93D" stroke-width="3"/><circle cx="60" cy="2" r="4.6" fill="#FF6FA5"/></g>`;
    case 'beret': return `<ellipse cx="56" cy="27" rx="30" ry="9" fill="#C0392B" transform="rotate(-8 56 27)"/><path d="M59 18 v-6" stroke="#8E2A1F" stroke-width="3" stroke-linecap="round"/>`;
    case 'flower': return [['#FF8FB8', 30], ['#FFD93D', 42], ['#8ED1FF', 54], ['#FF8FB8', 66], ['#B39DDB', 78], ['#FFD93D', 90]]
      .map(([c, x]) => `<g transform="translate(${x} ${x === 30 || x === 90 ? 30 : 26})">${[0, 72, 144, 216, 288].map(a => `<ellipse cx="0" cy="-3.4" rx="2.6" ry="3.4" fill="${c}" transform="rotate(${a})"/>`).join('')}<circle r="1.8" fill="#fff"/></g>`).join('');
    case 'chef': return `<rect x="40" y="20" width="40" height="13" rx="3" fill="#fff" stroke="#D6DCE6" stroke-width="1.5"/><path d="M40 22 C30 18 32 2 44 4 C46 -6 74 -6 76 4 C88 2 90 18 80 22Z" fill="#fff" stroke="#D6DCE6" stroke-width="1.5"/>`;
    case 'wizard': return `<path d="M40 30 L66 -4 L80 30Z" fill="#5B3FC4"/><path d="M66 -4 L72 -6" stroke="#5B3FC4" stroke-width="4" stroke-linecap="round"/><ellipse cx="60" cy="31" rx="32" ry="6" fill="#4630A0"/><path d="M58 18 l2 4 4 .6 -3 3 .8 4 -3.8 -2 -3.8 2 .8 -4 -3 -3 4 -.6z" fill="#FFD93D"/><circle cx="70" cy="10" r="1.6" fill="#FFD93D"/>`;
    case 'crown': return `<path d="M36 32 L36 14 L47 22 L60 8 L73 22 L84 14 L84 32Z" fill="#F7C531" stroke="#D99A00" stroke-width="1.8" stroke-linejoin="round"/><circle cx="60" cy="24" r="3.4" fill="#E64C88"/><circle cx="45" cy="27" r="2.4" fill="#5BC0EB"/><circle cx="75" cy="27" r="2.4" fill="#7BD389"/>`;
    default: return '';
  }
}

function acc(id, back) {
  if (back) return id === 'cape' ? `<path d="M30 40 C16 60 12 88 10 106 L44 100 L60 106 L76 100 L110 106 C108 88 104 60 90 40Z" fill="#E94B3C"/><path d="M30 40 C22 62 20 86 18 104" stroke="#C83A2D" stroke-width="2" fill="none"/>` : '';
  switch (id) {
    case 'glasses': return `<g fill="none" stroke="#3B2A22" stroke-width="2.4"><circle cx="45" cy="55" r="9"/><circle cx="75" cy="55" r="9"/><path d="M54 55 q6 -4 12 0"/></g><circle cx="45" cy="55" r="9" fill="#fff" opacity=".18"/><circle cx="75" cy="55" r="9" fill="#fff" opacity=".18"/>`;
    case 'shades': return `<path d="M33 49 h24 v6 a8 8 0 0 1 -8 8 h-8 a8 8 0 0 1 -8 -8z M63 49 h24 v6 a8 8 0 0 1 -8 8 h-8 a8 8 0 0 1 -8 -8z" fill="#1E2433"/><path d="M57 51 h6" stroke="#1E2433" stroke-width="3"/><path d="M37 52 l6 0" stroke="#fff" stroke-width="2" opacity=".6" stroke-linecap="round"/>`;
    case 'bowtie': return `<path d="M60 92 L46 84 L46 100Z M60 92 L74 84 L74 100Z" fill="#E94B3C"/><rect x="56" y="88" width="8" height="8" rx="2.4" fill="#C83A2D"/>`;
    case 'scarf': return `<path d="M22 82 C40 90 80 90 98 82 L98 92 C80 100 40 100 22 92Z" fill="#2EC4B6"/><path d="M76 92 L80 110 L90 108 L86 90Z" fill="#26A69A"/><path d="M30 86 v8 M42 89 v8 M54 90 v8 M66 90 v8" stroke="#fff" stroke-width="2.4" opacity=".6"/>`;
    case 'phones': return `<path d="M20 56 C20 18 100 18 100 56" stroke="#3B3F4C" stroke-width="5" fill="none"/><rect x="11" y="48" width="13" height="22" rx="6" fill="#FF6B3D"/><rect x="96" y="48" width="13" height="22" rx="6" fill="#FF6B3D"/>`;
    case 'star': return `<path d="M86 63 l2.4 4.8 5.3.8 -3.8 3.7 .9 5.3 -4.8 -2.5 -4.8 2.5 .9 -5.3 -3.8 -3.7 5.3 -.8z" fill="#FFD93D" stroke="#E5A800" stroke-width="1"/>`;
    default: return '';
  }
}

/**
 * keepy({ me, avatar, look, face, size, label })
 *  me: true でいまの プレイヤー（セーブの色・きせかえ・そだち）
 *  look: { color, hat, acc, bg, stage } または 対戦の lk 文字列
 */
export function keepy({ me = false, avatar = 0, look = null, face = 'idle', size = 96, label = '' } = {}) {
  if (me) { const s = get(); avatar = s.profile.avatar || 0; look = savedLook(s); }
  else if (typeof look === 'string') look = decodeLook(look);
  if (!look) return mascot({ avatar, face, size, label });
  const u = ++uid;
  const base = AVATARS[(avatar | 0) % AVATARS.length] || AVATARS[0];
  const col = itemById(look.color);
  let body = col ? col.body : base.body, top = col ? col.top : base.top, defs = '';
  if (body === 'rainbow') {
    defs = `<defs><linearGradient id="kr${u}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FF8A8A"/><stop offset=".25" stop-color="#FFD36B"/><stop offset=".5" stop-color="#7BE08E"/><stop offset=".75" stop-color="#6BC4FF"/><stop offset="1" stop-color="#B98CFF"/></linearGradient></defs>`;
    body = `url(#kr${u})`;
  }
  const st = Math.max(1, Math.min(5, look.stage | 0 || 2));
  const sc = STAGES[st - 1].scale;
  const h = itemById(look.hat);
  const lift = h ? h.lift : 0;
  // 背の高い ぼうし・はなでも はみ出さないように、上に のびた ぶんだけ 見る範囲を広げる
  const sproutTop = [15, 2, 2, -7, -12][st - 1] - lift;
  const highest = Math.min(sproutTop, h ? h.top : 26);
  const minY = 108 + (highest - 108) * sc - 3;
  const ext = Math.max(0, -minY);
  const vb = ext ? `${-ext / 2} ${-ext} ${120 + ext} ${120 + ext}` : '0 0 120 120';
  const sparkle = st >= 5 ? '<g class="mk-sparkle" fill="#FFD93D"><path d="M14 40 l1.5 3.5 3.5 1.5 -3.5 1.5 -1.5 3.5 -1.5 -3.5 -3.5 -1.5 3.5 -1.5z"/><path d="M106 30 l1.2 2.8 2.8 1.2 -2.8 1.2 -1.2 2.8 -1.2 -2.8 -2.8 -1.2 2.8 -1.2z"/></g>' : '';
  const el = svg(`
  <svg class="mascot keepy" viewBox="${vb}" width="${size}" height="${size}" ${label ? 'role="img"' : 'aria-hidden="true"'} data-stage="${st}">
    ${label ? '<title></title>' : ''}${defs}
    ${background(look.bg, u)}
    <ellipse cx="60" cy="110" rx="${34 * sc}" ry="5" class="mk-shadow"/>
    <g transform="translate(60 108) scale(${sc}) translate(-60 -108)">
      <g transform="translate(0 ${-lift})"><g class="mk-sprout">${sprout(st)}</g></g>
      <g class="mk-body">
        ${acc(look.acc, true)}
        <rect x="40" y="96" width="12" height="11" rx="5" fill="${body}" class="mk-foot"/>
        <rect x="68" y="96" width="12" height="11" rx="5" fill="${body}" class="mk-foot"/>
        <rect x="18" y="26" width="84" height="76" rx="22" fill="${body}"/>
        <rect x="18" y="26" width="84" height="76" rx="22" fill="none" class="mk-edge"/>
        <rect x="26" y="30" width="68" height="58" rx="17" fill="${top}"/>
        <ellipse cx="36" cy="68" rx="6" ry="3.6" class="mk-blush"/>
        <ellipse cx="84" cy="68" rx="6" ry="3.6" class="mk-blush"/>
        <g class="mk-face">${FACES[face] || FACES.idle}</g>
        ${acc(look.acc, false)}
        ${hat(look.hat)}
      </g>
    </g>
    ${sparkle}
  </svg>`);
  if (label) el.querySelector('title').textContent = label;
  return el;
}

/** 1 つの アイテムを見せる小さな絵（きせかえ画面のボタン用） */
export function itemPreview(it, { avatar = 0, stage = 2 } = {}) {
  const look = { color: '', hat: '', acc: '', bg: '', stage };
  look[it.slot] = it.id;
  return keepy({ avatar, look, face: 'happy', size: 64 });
}
