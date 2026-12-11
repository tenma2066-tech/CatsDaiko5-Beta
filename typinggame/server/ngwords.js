'use strict';
/*
 * ニックネームの確かめ（ランキングに出るので、子どもが見てもよい名前だけにする）。
 * - 形: NFKC でそろえ、前後の空白を取り、1〜12文字。文字・数字・空白・「ー・_-」だけ。
 * - 個人情報らしいもの（6桁以上の数字の並び＝電話番号やログインコード、@ や URL）は断る。
 * - NG語: カタカナ→ひらがな・小文字・記号/空白/のばし棒を取り除き・よくある数字の置きかえを戻してから、部分一致で探す。
 *   リストは小さく、上品に保つ（ここに書くのは、名前として明らかにふさわしくない語だけ）。
 */

// ひらがな（カタカナはひらがなにしてから比べる）と英小文字
const NG = [
  // 暴言・おどし
  'しね', '死ね', 'ころす', '殺す', 'ころせ', 'きえろ', '消えろ', 'うざい', 'きもい', 'きしょい', 'ぶす', 'ぶさいく',
  'ばか', '馬鹿', 'あほ', 'ごみくず', 'ざこ',
  // からだ・下品
  'うんこ', 'うんち', 'ちんこ', 'ちんちん', 'まんこ', 'おっぱい', 'えろ', 'せっくす', 'ぱんつ',
  // 差別語（ごく一部）
  'がいじ', 'きちがい',
  // 英語
  'fuck', 'shit', 'bitch', 'pussy', 'porn', 'sex', 'nigg', 'faggot', 'nazi', 'hitler', 'idiot', 'stupid', 'asshole', 'bastard', 'penis', 'vagina', 'boob',
  // 公式・運営を名乗るもの（なりすまし防止）
  'うんえい', '運営', 'admin', 'official', 'こうしき', '公式', 'せんせい', '先生',
];

const LEET = { '0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '8': 'b', '@': 'a', '$': 's', '!': 'i' };

function kataToHira(s) {
  return s.replace(/[ァ-ヶ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0x60));
}

/** 比べるための形（表示には使わない） */
function normalizeForCheck(s) {
  let t = kataToHira(String(s).normalize('NFKC').toLowerCase());
  t = t.replace(/[0-9@$!]/g, (c) => LEET[c] || c);
  // 小さい「っ」や「ー」・空白・記号をはさんでも見つかるように取り除く
  t = t.replace(/[\sー〜~・._\-*'"`^,、。!?！？()（）[\]【】「」/\\|+=<>#%&:;]/g, '').replace(/[っッ]/g, '');
  // 同じ字の3回以上の繰り返しは1つにする（ばかかか → ばか）
  t = t.replace(/(.)\1{2,}/gu, '$1');
  return t;
}

function hasNg(s) {
  const t = normalizeForCheck(s);
  const t2 = t.replace(/(.)\1+/gu, '$1');   // しぃねぇ 等ののばしも見る
  return NG.some((w) => { const n = normalizeForCheck(w); return t.includes(n) || t2.includes(n); });
}

const ALLOWED = /^[\p{L}\p{N}ー・_\- ]+$/u;

/**
 * ニックネームを確かめる。ok なら { ok:true, nick }（表示用にそろえたもの）、だめなら { ok:false, reason }
 * reason: 'empty' | 'long' | 'chars' | 'private' | 'ng'
 */
function checkNick(raw) {
  if (typeof raw !== 'string') return { ok: false, reason: 'empty' };
  const nick = raw.normalize('NFKC').replace(/\s+/g, ' ').trim();
  if (!nick) return { ok: false, reason: 'empty' };
  if ([...nick].length > 12) return { ok: false, reason: 'long' };
  if (!ALLOWED.test(nick)) return { ok: false, reason: 'chars' };
  if (/[0-9]{6,}/.test(nick.replace(/[\s_\-ー・]/g, ''))) return { ok: false, reason: 'private' };
  if (hasNg(nick)) return { ok: false, reason: 'ng' };
  return { ok: true, nick };
}

module.exports = { checkNick, hasNg, normalizeForCheck };
