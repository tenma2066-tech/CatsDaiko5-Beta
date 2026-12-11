// タイピングRPG「キーピーと ことばの いずみ」の せかい（オリジナル）。
// 文言は [ひらがな中心, ふつうの表記] の組。画面で t(...) を通して学年に合わせる。
//
// あらすじ：ことばの国の まんなかにある「ことばの いずみ」が、ノイズ大王ザザーンに にごらされた。
// いずみを まもっていた 5つの「ひかりの キー」は 国じゅうに ちらばってしまった。
// キーピーは タイピングの ちからで ノイズたちを しずめ、キーを とりもどす たびに でる。

/** てき（shape は art.js の形。c1/c2 は色） */
export const ENEMIES = {
  // 1. はじまりの はらっぱ
  pochi:   { name: ['ポチノイズ', 'ポチノイズ'], art: { shape: 'blob', c1: '#8FD16B', c2: '#5FAE45' } },
  happa:   { name: ['はっぱコウモリ', '葉っぱコウモリ'], art: { shape: 'wing', c1: '#7CC77A', c2: '#3F8F55' } },
  korori:  { name: ['ころりんいし', 'ころりん石'], art: { shape: 'rock', c1: '#B9AFA3', c2: '#8C8177' } },
  mogura:  { name: ['ミスモグラ', 'ミスモグラ'], art: { shape: 'mole', c1: '#9C7457', c2: '#6E4E3A' }, boss: true,
             patterns: ['barrier'], lines: [['ことばに あなを あけちゃうぞ！', '言葉に穴をあけてやる！'], ['うう… つちに もどるモグ…', 'うう… 土に戻るモグ…']] },
  // 2. ささやきの もり
  kinoko:  { name: ['キノコロ', 'キノコロ'], art: { shape: 'shroom', c1: '#E8735A', c2: '#F6E7D2' } },
  tsuta:   { name: ['ツタニョロ', 'ツタニョロ'], art: { shape: 'blob', c1: '#5BB37F', c2: '#2F7A52', stripe: true } },
  fukuro:  { name: ['ねぼすけフクロ', 'ねぼすけフクロ'], art: { shape: 'wing', c1: '#B08B67', c2: '#7A5B40' } },
  dororon: { name: ['ねむりダケ ドロロン', '眠りダケ ドロロン'], art: { shape: 'shroom', c1: '#9C6ADE', c2: '#EADCF8' }, boss: true,
             patterns: ['barrier', 'heal'], lines: [['みんな ねむって しまえ〜', 'みんな眠ってしまえ〜'], ['ふわぁ… めが さめた…', 'ふわぁ… 目が覚めた…']] },
  // 3. しおかぜの みなと
  kani:    { name: ['カニッパ', 'カニッパ'], art: { shape: 'crab', c1: '#F2795B', c2: '#C9533B' } },
  kurage:  { name: ['ぷかクラゲ', 'ぷかクラゲ'], art: { shape: 'jelly', c1: '#8EC9F5', c2: '#5A9BD5' } },
  shiodama:{ name: ['しおだま', '潮だま'], art: { shape: 'blob', c1: '#6FD3D0', c2: '#2FA3A6' } },
  okuton:  { name: ['うずまきダコ オクトン', '渦巻きダコ オクトン'], art: { shape: 'octo', c1: '#E35D8C', c2: '#B23B68' }, boss: true,
             patterns: ['barrier', 'charge'], lines: [['すみで ことばを まっくろに してやる！', '墨で言葉を真っ黒にしてやる！'], ['まいった… うみへ かえるよ…', '参った… 海へ帰るよ…']] },
  // 4. こおりの やま
  yukinko: { name: ['ゆきんこ', 'ゆきんこ'], art: { shape: 'blob', c1: '#F4FAFF', c2: '#B9D6EE' } },
  tsurara: { name: ['つららっこ', 'つららっこ'], art: { shape: 'rock', c1: '#BDE6FA', c2: '#7DBCE0', spike: true } },
  fubuki:  { name: ['フブキドリ', 'フブキドリ'], art: { shape: 'wing', c1: '#DCEBFA', c2: '#8FB2D6' } },
  gachikon:{ name: ['ひょうがの ガチコン', '氷河の ガチコン'], art: { shape: 'golem', c1: '#9ED2F0', c2: '#5D9DC8' }, boss: true,
             patterns: ['barrier', 'charge', 'rage'], lines: [['この やまは とおさない！', 'この山は通さない！'], ['こおりが… とけていく…', '氷が… 溶けていく…']] },
  // 5. ノイズの しろ
  zaza:    { name: ['ザザ', 'ザザ'], art: { shape: 'blob', c1: '#8A8FA8', c2: '#5B5F78', stripe: true } },
  bugbachi:{ name: ['バグばち', 'バグばち'], art: { shape: 'wing', c1: '#F7C844', c2: '#3B3550', stripe: true } },
  kage:    { name: ['ゆがみかげ', 'ゆがみ影'], art: { shape: 'jelly', c1: '#6D5A9E', c2: '#3E3166' } },
  zazaan:  { name: ['ノイズだいおう ザザーン', 'ノイズ大王 ザザーン'], art: { shape: 'king', c1: '#5B4A8E', c2: '#2E2455' }, boss: true,
             patterns: ['barrier', 'charge', 'rage', 'heal'], lines: [['ことばなど ノイズで かきけしてやる！', '言葉などノイズでかき消してやる！'], ['ば、ばかな… ことばの ひかりが…', 'ば、ばかな… 言葉の光が…']] },
};

/** 章。stages の最後がボス。scene は art.js の背景 */
export const CHAPTERS = [
  {
    id: 1, scene: 'meadow', recLv: 1,
    name: ['はじまりの はらっぱ', 'はじまりの原っぱ'],
    key: ['みどりの キー', '緑のキー'],
    intro: [
      ['kp', ['たいへん！ ことばの いずみが にごっちゃった！', '大変！ 言葉の泉が濁っちゃった！']],
      ['kp', ['ノイズだいおうの しわざだね。ひかりの キーを とりもどそう！', 'ノイズ大王のしわざだね。光のキーを取り戻そう！']],
      ['nv', ['ことばを うつと こうげき できるよ。ながい ことばほど つよい！', '言葉を打つと攻撃！ 長い言葉ほど強いよ。']],
    ],
    outro: [['kp', ['みどりの キーを とりもどした！ つぎは もりへ いこう。', '緑のキーを取り戻した！ 次は森へ行こう。']]],
    stages: [
      { name: ['ちいさな みち', '小さな道'], enemies: ['pochi', 'pochi'] },
      { name: ['おはなばたけ', 'お花畑'], enemies: ['happa', 'pochi'] },
      { name: ['かぜの おか', '風の丘'], enemies: ['korori', 'happa', 'pochi'] },
      { name: ['モグラの あな', 'モグラの穴'], enemies: ['mogura'] },
    ],
  },
  {
    id: 2, scene: 'forest', recLv: 3,
    name: ['ささやきの もり', 'ささやきの森'],
    key: ['あおばの キー', '青葉のキー'],
    intro: [
      ['kp', ['もりの なかは しずか… でも なにか いるよ。', '森の中は静か… でも何かいるよ。']],
      ['nv', ['ボスは「バリア」を はるよ。あかい ことばを はやく うって こわそう！', 'ボスは「バリア」を張るよ。赤い言葉を素早く打って壊そう！']],
    ],
    outro: [['kp', ['あおばの キー、ゲット！ しおの かおりが してきた。', '青葉のキー、ゲット！ 潮の香りがしてきた。']]],
    stages: [
      { name: ['きのこの こみち', 'きのこの小道'], enemies: ['kinoko', 'kinoko'] },
      { name: ['ツタの トンネル', 'ツタのトンネル'], enemies: ['tsuta', 'kinoko'] },
      { name: ['ふるい おおき', '古い大木'], enemies: ['fukuro', 'tsuta'] },
      { name: ['こもれびの いずみ', '木漏れ日の泉'], enemies: ['kinoko', 'fukuro', 'tsuta'] },
      { name: ['ねむりの ひろば', '眠りの広場'], enemies: ['dororon'] },
    ],
  },
  {
    id: 3, scene: 'sea', recLv: 5,
    name: ['しおかぜの みなと', '潮風の港'],
    key: ['なみの キー', '波のキー'],
    intro: [
      ['kp', ['うみだ！ でも なみが ざわざわ してる。', '海だ！ でも波がざわざわしてる。']],
      ['nv', ['「ためこうげき」に ちゅうい！ ためている あいだに ことばを 2つ うつと とめられるよ。', '「ため攻撃」に注意！ ためている間に言葉を2つ打つと止められるよ。']],
    ],
    outro: [['kp', ['なみの キーも とりもどした！ つぎは さむーい やまだ。', '波のキーも取り戻した！ 次は寒い山だ。']]],
    stages: [
      { name: ['すなはま', '砂浜'], enemies: ['kani', 'shiodama'] },
      { name: ['さんばし', '桟橋'], enemies: ['kurage', 'kani'] },
      { name: ['とうだい', '灯台'], enemies: ['shiodama', 'kurage', 'kani'] },
      { name: ['いわば', '岩場'], enemies: ['kani', 'kurage', 'shiodama'] },
      { name: ['うずしお', '渦潮'], enemies: ['okuton'] },
    ],
  },
  {
    id: 4, scene: 'snow', recLv: 8,
    name: ['こおりの やま', '氷の山'],
    key: ['ゆきの キー', '雪のキー'],
    intro: [
      ['kp', ['さむい〜！ ゆびが こおらないように、どんどん うとう！', '寒い〜！ 指が凍らないように、どんどん打とう！']],
      ['nv', ['ボスは HPが へると おこって はやく なるよ。', 'ボスはHPが減ると怒って速くなるよ。']],
    ],
    outro: [['kp', ['ゆきの キー！ のこりは ひとつ。ノイズの しろへ！', '雪のキー！ 残りは一つ。ノイズの城へ！']]],
    stages: [
      { name: ['やまの ふもと', '山のふもと'], enemies: ['yukinko', 'yukinko'] },
      { name: ['つららの どうくつ', 'つららの洞窟'], enemies: ['tsurara', 'yukinko'] },
      { name: ['ふぶきの おね', '吹雪の尾根'], enemies: ['fubuki', 'tsurara'] },
      { name: ['こおった みずうみ', '凍った湖'], enemies: ['yukinko', 'fubuki', 'tsurara'] },
      { name: ['ゆきの つりばし', '雪のつり橋'], enemies: ['fubuki', 'tsurara', 'fubuki'] },
      { name: ['ひょうがの いただき', '氷河の頂'], enemies: ['gachikon'] },
    ],
  },
  {
    id: 5, scene: 'castle', recLv: 10,
    name: ['ノイズの しろ', 'ノイズの城'],
    key: ['ひかりの キー', '光のキー'],
    intro: [
      ['kp', ['ここが ノイズの しろ… ザザーンは この おくに いる！', 'ここがノイズの城… ザザーンはこの奥にいる！']],
      ['kp', ['ここまで きた きみなら だいじょうぶ。いっしょに いこう！', 'ここまで来た君なら大丈夫。一緒に行こう！']],
    ],
    outro: [
      ['kp', ['やった！ 5つの キーが そろったよ！', 'やった！ 5つのキーがそろったよ！']],
      ['kp', ['ことばの いずみが キラキラ ひかってる。ありがとう、ゆうしゃ さん！', '言葉の泉がキラキラ光ってる。ありがとう、勇者さん！']],
    ],
    stages: [
      { name: ['しろの もん', '城の門'], enemies: ['zaza', 'zaza'] },
      { name: ['ノイズの ろうか', 'ノイズの廊下'], enemies: ['bugbachi', 'zaza'] },
      { name: ['かがみの へや', '鏡の部屋'], enemies: ['kage', 'bugbachi'] },
      { name: ['らせん かいだん', 'らせん階段'], enemies: ['zaza', 'kage', 'bugbachi'] },
      { name: ['ゆがみの まど', 'ゆがみの窓'], enemies: ['kage', 'bugbachi', 'kage'] },
      { name: ['だいおうの ま', '大王の間'], enemies: ['zazaan'] },
    ],
  },
];

export const NARRATOR = ['ガイド', 'ガイド'];
export const KEEPY = ['キーピー', 'キーピー'];

/** ステージの ID（'2-3' など） */
export const stageId = (ch, i) => `${ch}-${i + 1}`;

export function findStage(id) {
  const m = /^(\d+)-(\d+)$/.exec(String(id || ''));
  if (!m) return null;
  const ch = CHAPTERS.find(c => c.id === Number(m[1]));
  const i = Number(m[2]) - 1;
  if (!ch || !ch.stages[i]) return null;
  return { ch, i, stage: ch.stages[i], boss: i === ch.stages.length - 1, id: stageId(ch.id, i) };
}
