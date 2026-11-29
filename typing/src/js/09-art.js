/* ==========================================================================
 * Art — SVGによるオリジナルキャラクター・モンスター・アイコン・背景
 *  画像ファイルなし。すべてコードで描画するオリジナルデザイン。
 * ========================================================================== */
const Art = (() => {
  'use strict';
  const S = (t, a, c) => Util.svg(t, a, c);
  const COLORS = {
    coral: ['#FF8A6B', '#FFB49E', '#E5654A'], mint: ['#4FD1B0', '#9CEBD7', '#2FA88B'], sky: ['#6BB6FF', '#B5DAFF', '#3F8FE0'],
    lemon: ['#FFD25E', '#FFE9A8', '#E0AE2E'], grape: ['#A58CF5', '#CFC2FF', '#7B63D6'], choco: ['#B9825B', '#DDB595', '#8E5C3B'],
    rainbow: ['#FF8FB1', '#FFE3A8', '#8C7CF0'], peach: ['#FF9EC0', '#FFD1E1', '#E06E96'],
  };
  function root(vb, size, label) {
    const a = { viewBox: vb, width: size, height: size, class: 'art', focusable: 'false' };
    if (label) { a.role = 'img'; } else a['aria-hidden'] = 'true';
    const s = S('svg', a);
    if (label) s.appendChild(S('title', { text: label }));
    return s;
  }
  function eyes(g, cx, cy, gap, r, mood) {
    for (const dx of [-gap, gap]) {
      if (mood === 'happy') g.appendChild(S('path', { d: `M${cx + dx - r} ${cy + 1} Q${cx + dx} ${cy - r * 1.4} ${cx + dx + r} ${cy + 1}`, stroke: '#2D3047', 'stroke-width': 3.2, fill: 'none', 'stroke-linecap': 'round' }));
      else {
        g.appendChild(S('ellipse', { cx: cx + dx, cy, rx: r * 0.85, ry: r * (mood === 'wow' ? 1.25 : 1.05), fill: '#2D3047' }));
        g.appendChild(S('circle', { cx: cx + dx + r * 0.3, cy: cy - r * 0.4, r: r * 0.32, fill: '#fff' }));
      }
    }
  }
  function mouth(g, cx, cy, mood) {
    const d = mood === 'sad' ? `M${cx - 6} ${cy + 3} Q${cx} ${cy - 3} ${cx + 6} ${cy + 3}` :
      mood === 'wow' ? null : mood === 'think' ? `M${cx - 5} ${cy} L${cx + 5} ${cy}` : `M${cx - 7} ${cy - 1} Q${cx} ${cy + 7} ${cx + 7} ${cy - 1}`;
    if (d) g.appendChild(S('path', { d, stroke: '#2D3047', 'stroke-width': 3, fill: mood === 'happy' ? '#FF6F7D' : 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));
    else g.appendChild(S('ellipse', { cx, cy: cy + 2, rx: 4, ry: 5, fill: '#2D3047' }));
  }

  const HATS = {
    cap: () => [S('path', { d: 'M30 34 Q60 6 90 34 Z', fill: '#3F8FE0' }), S('path', { d: 'M78 32 Q98 30 104 38 L80 38 Z', fill: '#2E6FB5' }), S('circle', { cx: 60, cy: 14, r: 3.5, fill: '#FFD25E' })],
    ribbon: () => [S('path', { d: 'M60 24 L40 12 L42 34 Z', fill: '#FF6F9F' }), S('path', { d: 'M60 24 L80 12 L78 34 Z', fill: '#FF6F9F' }), S('circle', { cx: 60, cy: 24, r: 6, fill: '#E0487D' })],
    leaf: () => [S('path', { d: 'M60 30 Q52 8 72 4 Q74 22 60 30 Z', fill: '#4CC47A' }), S('path', { d: 'M60 30 Q64 16 70 8', stroke: '#2E9A57', 'stroke-width': 2, fill: 'none' })],
    phones: () => [S('path', { d: 'M24 54 Q24 14 60 14 Q96 14 96 54', stroke: '#4A4E69', 'stroke-width': 7, fill: 'none' }), S('rect', { x: 14, y: 46, width: 16, height: 24, rx: 6, fill: '#FF7A59' }), S('rect', { x: 90, y: 46, width: 16, height: 24, rx: 6, fill: '#FF7A59' })],
    star: () => [S('path', { d: 'M60 4 L65 18 L80 18 L68 27 L72 41 L60 32 L48 41 L52 27 L40 18 L55 18 Z', fill: '#FFD25E', stroke: '#E0AE2E', 'stroke-width': 2 })],
    crown: () => [S('path', { d: 'M36 34 L40 12 L52 24 L60 8 L68 24 L80 12 L84 34 Z', fill: '#FFD25E', stroke: '#E0AE2E', 'stroke-width': 2, 'stroke-linejoin': 'round' }), S('circle', { cx: 60, cy: 26, r: 3.5, fill: '#FF6F9F' })],
    grad: () => [S('path', { d: 'M28 22 L60 10 L92 22 L60 34 Z', fill: '#2D3047' }), S('rect', { x: 44, y: 24, width: 32, height: 12, fill: '#2D3047' }), S('path', { d: 'M86 24 L86 40', stroke: '#FFD25E', 'stroke-width': 3 })],
    sakura: () => [0, 72, 144, 216, 288].map(a => S('ellipse', { cx: 82, cy: 20, rx: 5, ry: 9, fill: '#FFB7CF', transform: `rotate(${a} 82 28)` })).concat([S('circle', { cx: 82, cy: 28, r: 3, fill: '#FF6F9F' })]),
    straw: () => [S('ellipse', { cx: 60, cy: 32, rx: 46, ry: 9, fill: '#F2CF7B' }), S('path', { d: 'M38 32 Q60 0 82 32 Z', fill: '#F7DB92' }), S('rect', { x: 38, y: 26, width: 44, height: 6, fill: '#E5654A' })],
    witch: () => [S('ellipse', { cx: 60, cy: 32, rx: 42, ry: 8, fill: '#5B4A9E' }), S('path', { d: 'M40 32 L66 -2 L80 32 Z', fill: '#6C58B8' }), S('rect', { x: 44, y: 26, width: 34, height: 5, fill: '#FFD25E' })],
    santa: () => [S('path', { d: 'M32 34 Q56 0 88 20 L84 34 Z', fill: '#E5484D' }), S('rect', { x: 28, y: 30, width: 64, height: 9, rx: 4.5, fill: '#fff' }), S('circle', { cx: 90, cy: 20, r: 6, fill: '#fff' })],
  };
  const ACCS = {
    glasses: () => [S('circle', { cx: 46, cy: 64, r: 10, fill: 'none', stroke: '#2D3047', 'stroke-width': 2.5 }), S('circle', { cx: 74, cy: 64, r: 10, fill: 'none', stroke: '#2D3047', 'stroke-width': 2.5 }), S('path', { d: 'M56 64 L64 64', stroke: '#2D3047', 'stroke-width': 2.5 })],
    scarf: () => [S('path', { d: 'M26 92 Q60 104 94 92 L94 100 Q60 112 26 100 Z', fill: '#E5484D' }), S('rect', { x: 76, y: 98, width: 10, height: 18, rx: 3, fill: '#C93A3F' })],
    bow: () => [S('path', { d: 'M60 98 L46 90 L46 106 Z', fill: '#5AA9FF' }), S('path', { d: 'M60 98 L74 90 L74 106 Z', fill: '#5AA9FF' }), S('circle', { cx: 60, cy: 98, r: 4, fill: '#3F8FE0' })],
    cape: () => [S('path', { d: 'M24 50 L10 112 L110 112 L96 50 Z', fill: '#E5484D', opacity: 0.9 })],
    wand: () => [S('path', { d: 'M100 108 L110 72', stroke: '#8E5C3B', 'stroke-width': 4, 'stroke-linecap': 'round' }), S('path', { d: 'M110 60 L113 68 L121 68 L115 73 L117 81 L110 76 L103 81 L105 73 L99 68 L107 68 Z', fill: '#FFD25E' })],
  };

  /** マスコット「キーポン」（キーのかたちの いきもの） */
  function mascot(o = {}) {
    const [c1, c2, c3] = COLORS[o.color] || COLORS.coral;
    const s = root('0 0 120 120', o.size || 120, o.label);
    const g = S('g', { class: 'mascot-body' });
    if (o.acc === 'cape') ACCS.cape().forEach(n => g.appendChild(n));
    g.appendChild(S('ellipse', { cx: 60, cy: 114, rx: 34, ry: 5, fill: '#000', opacity: 0.08 }));
    g.appendChild(S('rect', { x: 40, y: 98, width: 14, height: 14, rx: 6, fill: c3 }));
    g.appendChild(S('rect', { x: 66, y: 98, width: 14, height: 14, rx: 6, fill: c3 }));
    g.appendChild(S('rect', { x: 18, y: 30, width: 84, height: 76, rx: 24, fill: c3 }));
    g.appendChild(S('rect', { x: 18, y: 26, width: 84, height: 74, rx: 24, fill: c1 }));
    g.appendChild(S('rect', { x: 28, y: 34, width: 64, height: 52, rx: 18, fill: c2, opacity: 0.65 }));
    if (o.color === 'rainbow') g.appendChild(S('path', { d: 'M28 80 Q60 60 92 80', stroke: '#5AA9FF', 'stroke-width': 4, fill: 'none', opacity: 0.6 }));
    g.appendChild(S('path', { d: 'M60 26 Q58 14 64 8', stroke: c3, 'stroke-width': 3, fill: 'none', 'stroke-linecap': 'round' }));
    g.appendChild(S('circle', { cx: 65, cy: 7, r: 5, fill: '#FFD25E' }));
    const mood = o.mood || 'normal';
    eyes(g, 60, 62, 14, 6, mood);
    g.appendChild(S('ellipse', { cx: 34, cy: 74, rx: 6, ry: 4, fill: '#FF6F7D', opacity: 0.45 }));
    g.appendChild(S('ellipse', { cx: 86, cy: 74, rx: 6, ry: 4, fill: '#FF6F7D', opacity: 0.45 }));
    mouth(g, 60, 78, mood);
    if (o.acc && ACCS[o.acc] && o.acc !== 'cape') ACCS[o.acc]().forEach(n => g.appendChild(n));
    if (o.hat && HATS[o.hat]) HATS[o.hat]().forEach(n => g.appendChild(n));
    s.appendChild(g);
    return s;
  }

  /** ペット（たまご→ちび→3つの しんかけい） */
  function pet(p, size = 110) {
    const s = root('0 0 120 120', size, 'ペットの ' + (Progress.PET_NAMES[p.kind] || ''));
    const g = S('g', { class: 'pet-body ' + (p.stage === 0 ? 'egg-wobble' : 'pet-bounce') });
    g.appendChild(S('ellipse', { cx: 60, cy: 112, rx: 30, ry: 5, fill: '#000', opacity: 0.08 }));
    if (p.stage === 0) {
      g.appendChild(S('ellipse', { cx: 60, cy: 66, rx: 32, ry: 42, fill: '#FFF6E0', stroke: '#F0D9A8', 'stroke-width': 3 }));
      [[46, 50, 7], [72, 60, 5], [56, 86, 6], [76, 86, 4]].forEach(([x, y, r]) => g.appendChild(S('circle', { cx: x, cy: y, r, fill: '#FFB49E' })));
    } else {
      const k = p.kind;
      const col = k === 'kirari' ? ['#A9C8FF', '#E3EDFF'] : k === 'hayate' ? ['#FFC24D', '#FFE4A3'] : k === 'morimori' ? ['#6FD38E', '#C3F0CF'] : ['#FFB0C8', '#FFE0EA'];
      const scale = [1, 0.8, 0.92, 1, 1.06][p.stage];
      const body = S('g', { transform: `translate(60 70) scale(${scale}) translate(-60 -70)` });
      if (k === 'kirari') body.appendChild(S('path', { d: 'M60 18 L98 60 L60 108 L22 60 Z', fill: col[0], stroke: '#7FA6F0', 'stroke-width': 3, 'stroke-linejoin': 'round' }));
      else if (k === 'hayate') { body.appendChild(S('path', { d: 'M24 52 L8 30 L34 40 Z', fill: col[0] })); body.appendChild(S('path', { d: 'M96 52 L112 30 L86 40 Z', fill: col[0] })); body.appendChild(S('ellipse', { cx: 60, cy: 70, rx: 38, ry: 34, fill: col[0] })); }
      else body.appendChild(S('ellipse', { cx: 60, cy: 70, rx: 40, ry: 36, fill: col[0] }));
      body.appendChild(S('ellipse', { cx: 60, cy: 78, rx: 24, ry: 18, fill: col[1] }));
      if (k === 'morimori') body.appendChild(S('path', { d: 'M60 34 Q50 14 66 10 Q70 26 60 34 Z', fill: '#3FA864' }));
      eyes(body, 60, 64, 13, 5.5, p.happy ? 'happy' : 'normal');
      mouth(body, 60, 78, 'happy');
      if (p.stage >= 4) body.appendChild(S('path', { d: 'M42 26 L46 12 L54 22 L60 8 L66 22 L74 12 L78 26 Z', fill: '#FFD25E' }));
      g.appendChild(body);
      if (p.stage >= 3) for (const [x, y] of [[18, 30], [102, 40], [96, 96]]) g.appendChild(S('path', { d: `M${x} ${y - 6} L${x + 2} ${y - 2} L${x + 6} ${y} L${x + 2} ${y + 2} L${x} ${y + 6} L${x - 2} ${y + 2} L${x - 6} ${y} L${x - 2} ${y - 2} Z`, fill: '#FFD25E', class: 'twinkle' }));
    }
    s.appendChild(g);
    return s;
  }

  /* ---- モンスター（オリジナル。図鑑に登録される） ---- */
  const MONSTERS = [
    { id: 'm_puni', name: 'ぷにまる', body: 'blob', hue: 200, eyes: 2, horns: 0, hp: 1, desc: 'ぷにぷにの からだで ことばを はねかえす。' },
    { id: 'm_tsuno', name: 'つのぴょん', body: 'round', hue: 30, eyes: 2, horns: 1, hp: 1, desc: 'つのが 1本。ぴょんぴょん はねるのが すき。' },
    { id: 'm_kororin', name: 'ころりん', body: 'round', hue: 120, eyes: 2, horns: 0, hp: 1, desc: 'さかみちを ころがって あそぶ。' },
    { id: 'm_fuwa', name: 'ふわもこ', body: 'cloud', hue: 280, eyes: 2, horns: 0, hp: 1, desc: 'くものように ふわふわ うかぶ。' },
    { id: 'm_medaman', name: 'めだまん', body: 'blob', hue: 340, eyes: 1, horns: 0, hp: 1, desc: 'おおきな 1つめで なんでも みている。' },
    { id: 'm_toge', name: 'とげとげ', body: 'spiky', hue: 90, eyes: 2, horns: 0, hp: 2, desc: 'とげは やわらかいので いたくない。' },
    { id: 'm_shizuku', name: 'しずくん', body: 'drop', hue: 210, eyes: 2, horns: 0, hp: 1, desc: 'あめの日に げんきに なる。' },
    { id: 'm_hono', name: 'ほのっぴ', body: 'drop', hue: 12, eyes: 2, horns: 0, hp: 2, desc: 'ほっぺが いつも あたたかい。' },
    { id: 'm_happa', name: 'はっぱる', body: 'round', hue: 100, eyes: 2, horns: 2, hp: 1, desc: 'あたまの はっぱで ひなたぼっこ。' },
    { id: 'm_iwa', name: 'いわごろ', body: 'rock', hue: 30, eyes: 2, horns: 0, hp: 3, desc: 'かたいけど こころは やさしい。' },
    { id: 'm_kabo', name: 'かぼぽん', body: 'round', hue: 28, eyes: 3, horns: 0, hp: 2, desc: 'あきに なると あらわれる。' },
    { id: 'm_koori', name: 'こおりん', body: 'spiky', hue: 190, eyes: 2, horns: 0, hp: 2, desc: 'ひんやり つめたい からだ。' },
    { id: 'm_biri', name: 'びりりん', body: 'spiky', hue: 52, eyes: 2, horns: 2, hp: 2, desc: 'さわると ちょっと しびれる。' },
    { id: 'm_obake', name: 'おばけっと', body: 'ghost', hue: 250, eyes: 2, horns: 0, hp: 2, desc: 'ひかりが すこし にがて。' },
    { id: 'm_suna', name: 'すなぼう', body: 'tall', hue: 40, eyes: 2, horns: 0, hp: 2, desc: 'さばくを ゆっくり あるく。' },
    { id: 'm_kuzu', name: 'ほしくず', body: 'star', hue: 50, eyes: 2, horns: 0, hp: 2, desc: 'よぞらから おちてきた ちいさな ほし。' },
    { id: 'm_kinoko', name: 'きのこっこ', body: 'round', hue: 0, eyes: 2, horns: 0, hp: 2, desc: 'あめの あとに もりで ひょっこり。' },
    { id: 'm_kumokun', name: 'わたぐもくん', body: 'cloud', hue: 200, eyes: 2, horns: 0, hp: 1, desc: 'そらの さんぽが だいすき。' },
    { id: 'm_tsurara', name: 'つららっぴ', body: 'drop', hue: 185, eyes: 2, horns: 1, hp: 3, desc: 'さむい ひに あらわれる。' },
    { id: 'm_gearko', name: 'ねじまき', body: 'gear', hue: 35, eyes: 2, horns: 0, hp: 3, desc: 'ねじを まくと はしりだす。' },
    // ボス
    { id: 'm_pochi', name: 'ぽちゃリーダー', body: 'blob', hue: 190, eyes: 2, horns: 2, hp: 12, boss: true, desc: 'はらっぱの ぷにまるたちの リーダー。' },
    { id: 'm_moku', name: 'もくもくだいおう', body: 'cloud', hue: 120, eyes: 2, horns: 2, hp: 14, boss: true, desc: 'もりの きりを あやつる。' },
    { id: 'm_kurage', name: 'ぷるぷるクラゲ', body: 'ghost', hue: 300, eyes: 2, horns: 0, hp: 16, boss: true, desc: 'うみの しずかな ぬし。' },
    { id: 'm_gear', name: 'ガタゴトギア', body: 'gear', hue: 210, eyes: 1, horns: 0, hp: 18, boss: true, desc: 'とけいとうの はぐるま。' },
    { id: 'm_yuki', name: 'ゆきだまジャイアント', body: 'round', hue: 200, eyes: 2, horns: 1, hp: 20, boss: true, desc: 'こうげんの おおきな ゆきだま。' },
    { id: 'm_hoshi', name: 'きらぼしナイト', body: 'star', hue: 45, eyes: 2, horns: 0, hp: 22, boss: true, desc: 'とうを まもる ほしの きし。' },
    { id: 'm_kumo', name: 'もじぐも', body: 'cloud', hue: 260, eyes: 3, horns: 0, hp: 26, boss: true, desc: 'もじを たべてしまう さびしがりや。' },
    { id: 'm_king', name: 'にじいろキング', body: 'round', hue: 330, eyes: 2, horns: 2, hp: 30, boss: true, desc: 'にじの おしろの おうさま。' },
    { id: 'm_umi', name: 'うみぼうず', body: 'ghost', hue: 210, eyes: 2, horns: 0, hp: 32, boss: true, desc: 'あらしの うみに すむ ぬし。' },
    { id: 'm_sabaku', name: 'さばくの ゴーレム', body: 'rock', hue: 38, eyes: 1, horns: 2, hp: 34, boss: true, desc: 'すなの なかで ねむっていた。' },
    { id: 'm_kazan', name: 'かざんドラゴ', body: 'spiky', hue: 8, eyes: 2, horns: 2, hp: 38, boss: true, desc: 'マグマの ちからを もつ。' },
    { id: 'm_tokei', name: 'ときの まじん', body: 'star', hue: 270, eyes: 3, horns: 2, hp: 44, boss: true, desc: 'じかんを とめようとする なぞの そんざい。' },
  ];
  const MON = Object.fromEntries(MONSTERS.map(m => [m.id, m]));
  const hsl = (h, s, l) => `hsl(${h} ${s}% ${l}%)`;
  function monster(id, size = 120, o = {}) {
    const m = MON[id] || MONSTERS[0];
    const s = root('0 0 120 120', size, o.label ? m.name : null);
    const g = S('g', { class: 'mon ' + (o.cls || '') });
    const c = hsl(m.hue, 70, o.silhouette ? 20 : 62), c2 = hsl(m.hue, 80, o.silhouette ? 25 : 82), c3 = hsl(m.hue, 55, o.silhouette ? 15 : 45);
    g.appendChild(S('ellipse', { cx: 60, cy: 112, rx: 34, ry: 5, fill: '#000', opacity: 0.1 }));
    if (m.horns) {
      const hs = m.horns === 1 ? [60] : [40, 80];
      hs.forEach(x => g.appendChild(S('path', { d: `M${x - 7} 34 L${x} 12 L${x + 7} 34 Z`, fill: c3 })));
    }
    const body = {
      blob: `M22 96 Q14 50 40 34 Q60 22 80 34 Q106 50 98 96 Q60 108 22 96 Z`,
      round: `M60 28 A38 38 0 1 1 59.9 28 Z`,
      cloud: `M30 96 Q10 92 16 72 Q8 52 30 50 Q32 28 54 32 Q66 18 82 32 Q104 32 102 56 Q114 74 98 94 Q60 104 30 96 Z`,
      spiky: `M60 22 L70 36 L88 30 L86 48 L104 56 L90 68 L100 86 L80 88 L74 104 L60 92 L46 104 L40 88 L20 86 L30 68 L16 56 L34 48 L32 30 L50 36 Z`,
      drop: `M60 16 Q96 60 92 80 Q88 106 60 106 Q32 106 28 80 Q24 60 60 16 Z`,
      ghost: `M24 100 L24 58 Q24 24 60 24 Q96 24 96 58 L96 100 L84 92 L72 102 L60 92 L48 102 L36 92 Z`,
      rock: `M20 96 L28 52 L48 34 L78 32 L98 56 L102 96 Z`,
      tall: `M38 104 L36 40 Q36 18 60 18 Q84 18 84 40 L82 104 Z`,
      star: `M60 12 L72 44 L106 46 L80 66 L90 100 L60 80 L30 100 L40 66 L14 46 L48 44 Z`,
      gear: `M54 14 L66 14 L68 26 L80 30 L90 22 L98 30 L90 40 L94 52 L106 54 L106 66 L94 68 L90 80 L98 90 L90 98 L80 90 L68 94 L66 106 L54 106 L52 94 L40 90 L30 98 L22 90 L30 80 L26 68 L14 66 L14 54 L26 52 L30 40 L22 30 L30 22 L40 30 L52 26 Z`,
    }[m.body];
    g.appendChild(S('path', { d: body, fill: c, stroke: c3, 'stroke-width': 3, 'stroke-linejoin': 'round' }));
    g.appendChild(S('ellipse', { cx: 60, cy: 80, rx: 20, ry: 12, fill: c2, opacity: 0.7 }));
    if (!o.silhouette) {
      if (m.eyes === 1) { g.appendChild(S('circle', { cx: 60, cy: 60, r: 12, fill: '#fff' })); g.appendChild(S('circle', { cx: 62, cy: 61, r: 6, fill: '#2D3047' })); }
      else if (m.eyes === 3) [44, 60, 76].forEach((x, i) => { g.appendChild(S('circle', { cx: x, cy: i === 1 ? 52 : 60, r: 6, fill: '#fff' })); g.appendChild(S('circle', { cx: x + 1, cy: (i === 1 ? 52 : 60) + 1, r: 3, fill: '#2D3047' })); });
      else eyes(g, 60, 60, 13, 6, o.hurt ? 'happy' : 'normal');
      g.appendChild(S('path', { d: m.boss ? 'M48 78 Q60 86 72 78 L68 76 L64 80 L60 76 L56 80 L52 76 Z' : 'M52 78 Q60 84 68 78', stroke: '#2D3047', 'stroke-width': 2.5, fill: m.boss ? '#fff' : 'none', 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
    }
    if (m.boss) g.appendChild(S('path', { d: 'M46 20 L50 8 L56 16 L60 4 L64 16 L70 8 L74 20 Z', fill: '#FFD25E', stroke: '#E0AE2E', 'stroke-width': 1.5 }));
    s.appendChild(g);
    return s;
  }

  /* ---- アイコン（24x24） ---- */
  const ICONS = {
    back: 'M15 5 L8 12 L15 19', home: 'M4 11 L12 4 L20 11 M6 10 V20 H18 V10', gear: 'M12 8 A4 4 0 1 0 12.01 8 M12 2 V5 M12 19 V22 M2 12 H5 M19 12 H22 M4.9 4.9 L7 7 M17 17 L19.1 19.1 M4.9 19.1 L7 17 M17 7 L19.1 4.9',
    star: 'M12 3 L14.6 9 L21 9.3 L16 13.4 L17.8 20 L12 16.3 L6.2 20 L8 13.4 L3 9.3 L9.4 9 Z', play: 'M8 5 L19 12 L8 19 Z', pause: 'M8 5 V19 M16 5 V19',
    sound: 'M4 9 H8 L13 5 V19 L8 15 H4 Z M16 9 Q19 12 16 15 M18 6 Q23 12 18 18', mute: 'M4 9 H8 L13 5 V19 L8 15 H4 Z M16 9 L21 15 M21 9 L16 15',
    trophy: 'M7 4 H17 V9 A5 5 0 0 1 7 9 Z M7 6 H4 Q4 11 8 11 M17 6 H20 Q20 11 16 11 M12 14 V18 M8 20 H16', book: 'M4 5 Q8 3 12 6 Q16 3 20 5 V19 Q16 17 12 20 Q8 17 4 19 Z M12 6 V20',
    map: 'M3 6 L9 4 L15 6 L21 4 V18 L15 20 L9 18 L3 20 Z M9 4 V18 M15 6 V20', people: 'M9 11 A3.5 3.5 0 1 0 9.01 11 M3 20 Q3 14 9 14 Q15 14 15 20 M16 11 A3 3 0 1 0 16.01 11 M15.5 14 Q21 14 21 20',
    keyboard: 'M3 7 H21 V17 H3 Z M6 10 H7 M10 10 H11 M14 10 H15 M18 10 H19 M7 14 H17', chart: 'M4 20 V4 M4 20 H20 M8 16 V12 M12 16 V8 M16 16 V10',
    heart: 'M12 20 Q3 13 4.5 8 Q6 4 12 7 Q18 4 19.5 8 Q21 13 12 20 Z', bag: 'M5 8 H19 L18 20 H6 Z M9 8 Q9 4 12 4 Q15 4 15 8', check: 'M5 12 L10 17 L19 7', cross: 'M6 6 L18 18 M18 6 L6 18',
    teacher: 'M3 5 H21 V15 H3 Z M8 15 L6 20 M16 15 L18 20 M7 9 H13', help: 'M9 9 Q9 5 12 5 Q15 5 15 8 Q15 10 12 11 V13 M12 17 V17.5', refresh: 'M20 12 A8 8 0 1 1 17 5.7 M20 4 V9 H15',
    link: 'M10 14 L14 10 M8 12 L5.5 14.5 A3.5 3.5 0 0 0 10.5 19.5 L13 17 M16 12 L18.5 9.5 A3.5 3.5 0 0 0 13.5 4.5 L11 7', flag: 'M5 21 V4 M5 4 H17 L14 8 L17 12 H5',
    shield: 'M12 3 L20 6 V12 Q20 18 12 21 Q4 18 4 12 V6 Z', exit: 'M10 5 H5 V19 H10 M14 8 L18 12 L14 16 M18 12 H9', bolt: 'M13 3 L5 13 H11 L10 21 L19 10 H13 Z',
  };
  function icon(name, size = 22) {
    const s = S('svg', { viewBox: '0 0 24 24', width: size, height: size, class: 'icon', 'aria-hidden': 'true', focusable: 'false' });
    const filled = name === 'star' || name === 'play' || name === 'heart' || name === 'bolt';
    s.appendChild(S('path', { d: ICONS[name] || ICONS.help, fill: filled ? 'currentColor' : 'none', stroke: 'currentColor', 'stroke-width': 2.2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));
    return s;
  }

  /** 背景の飾り（テーマ別） */
  function backdrop(theme) {
    const s = S('svg', { viewBox: '0 0 1200 800', preserveAspectRatio: 'xMidYMax slice', class: 'backdrop-svg', 'aria-hidden': 'true', focusable: 'false' });
    const add = (t, a) => s.appendChild(S(t, a));
    const cloud = (x, y, k, fill = '#fff') => add('path', { d: `M${x} ${y} q${20 * k} -${30 * k} ${50 * k} -${10 * k} q${30 * k} -${30 * k} ${60 * k} 0 q${30 * k} 0 ${30 * k} ${20 * k} z`, fill, opacity: 0.85, class: 'drift' });
    const t = theme.replace('theme_', '');
    if (t === 'night' || t === 'space') {
      for (let i = 0; i < 60; i++) { const r = Util.seeded(i * 77)(); add('circle', { cx: (i * 197) % 1200, cy: (i * 131) % 520, r: 1 + r * 2.2, fill: '#fff', opacity: 0.4 + r * 0.6, class: i % 7 === 0 ? 'twinkle' : '' }); }
      if (t === 'space') { add('circle', { cx: 980, cy: 160, r: 70, fill: '#FFB46B' }); add('ellipse', { cx: 980, cy: 160, rx: 120, ry: 22, fill: 'none', stroke: '#FFE0B0', 'stroke-width': 8, opacity: 0.8 }); add('circle', { cx: 200, cy: 620, r: 220, fill: '#5C4BA8', opacity: 0.6 }); }
      else { add('circle', { cx: 980, cy: 150, r: 56, fill: '#FFF3C4' }); add('path', { d: 'M0 700 Q300 600 600 680 T1200 660 V800 H0 Z', fill: '#2B2F5C' }); }
      return s;
    }
    const hills = { sky: ['#9BE0A6', '#7ACF8C'], forest: ['#5DBB76', '#3E9A5C'], sea: ['#F7E2B0', '#4FB7E8'], candy: ['#FFC9DE', '#FFB0CE'], sakura: ['#B9E6A8', '#FFC9DE'],
      summer: ['#8ED8F8', '#4FB7E8'], autumn: ['#F5B66E', '#E58F4B'], snow: ['#FFFFFF', '#E3F0FF'], castle: ['#C8B7FF', '#A58CF5'] }[t] || ['#9BE0A6', '#7ACF8C'];
    cloud(120, 160, 1.4); cloud(760, 110, 1.1); cloud(1000, 240, 0.9);
    add('path', { d: 'M0 640 Q250 540 520 620 T1200 600 V800 H0 Z', fill: hills[0] });
    add('path', { d: 'M0 700 Q350 620 700 700 T1200 690 V800 H0 Z', fill: hills[1] });
    if (t === 'forest') for (let i = 0; i < 9; i++) { const x = 60 + i * 140; add('rect', { x: x - 8, y: 600, width: 16, height: 60, fill: '#8E5C3B' }); add('circle', { cx: x, cy: 590, r: 46, fill: i % 2 ? '#3E9A5C' : '#4FAE6C' }); }
    if (t === 'sea') { add('path', { d: 'M0 610 Q100 590 200 610 T400 610 T600 610 T800 610 T1000 610 T1200 610 V800 H0 Z', fill: '#4FB7E8' }); add('circle', { cx: 1040, cy: 140, r: 60, fill: '#FFD25E' }); }
    if (t === 'candy') for (let i = 0; i < 6; i++) add('circle', { cx: 150 + i * 190, cy: 560 + (i % 2) * 30, r: 26, fill: ['#FF8FB1', '#FFD25E', '#9CEBD7'][i % 3] });
    if (t === 'castle') { add('rect', { x: 520, y: 380, width: 160, height: 260, fill: '#fff', opacity: 0.9 }); [500, 660].forEach(x => { add('rect', { x, y: 330, width: 40, height: 310, fill: '#fff' }); add('path', { d: `M${x - 6} 330 L${x + 20} 280 L${x + 46} 330 Z`, fill: '#FF8FB1' }); }); add('path', { d: 'M580 640 V560 Q600 530 620 560 V640 Z', fill: '#A58CF5' }); }
    return s;
  }
  return { mascot, pet, monster, MONSTERS, MON, icon, backdrop, COLORS };
})();
