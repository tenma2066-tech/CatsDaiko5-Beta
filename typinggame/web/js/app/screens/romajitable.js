// ローマ字ひょう：エンジンが うけつける つづりを ぜんぶ見せる。行を おすと すぐ れんしゅう。
import { h } from '../dom.js';
import { get } from '../store.js';
import { t } from '../text.js';
import { screenHead } from '../ui.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';
import { sfx } from '../audio.js';
import { engine } from '../engine.js';
import { ROW_GROUPS } from '../kanarows.js';

/** そのかなの つづり（うけつけるもの全部）と、ヘボン式・訓令式の おすすめ */
function spellingsOf(kana) {
  const e = engine();
  const table = e.ROMAJI_TABLE || {};
  const hep = e.toRomaji ? e.toRomaji(kana, 'hepburn') : null;
  const kun = e.toRomaji ? e.toRomaji(kana, 'kunrei') : null;
  let all = table[kana] ? [...table[kana]] : [];
  if (kana.startsWith('っ') && kana.length > 1) {
    // っ＋次の音：子音を かさねる（れい：っか → kka）、xtu/ltu ＋ 音 も OK
    const rest = table[kana.slice(1)] || [];
    all = rest.map(r => r[0] + r).concat((table['っ'] || []).slice(0, 2).map(x => x + (rest[0] || '')));
  } else if (kana.startsWith('ん') && kana.length > 1) {
    const rest = table[kana.slice(1)] || [];
    const ok1 = rest.filter(r => !/^[aiueony']/.test(r));
    all = ok1.map(r => 'n' + r).concat(rest.map(r => 'nn' + r));
  } else if (kana === 'ん') {
    all = ['nn', 'xn', "n'", 'n'];
  }
  if (hep && !all.includes(hep)) all.unshift(hep);
  return { all: [...new Set(all)], hep, kun };
}

export default function romajitable() {
  const style = get().settings.style === 'kunrei' ? 'kunrei' : 'hepburn';
  const practice = (id) => { sfx.click(); go('play', { mode: 'practice', list: 'row-' + id }); };

  const cell = (kana) => {
    if (!kana) return h('span.rt-cell.is-empty', { 'aria-hidden': 'true' });
    const sp = spellingsOf(kana);
    return h('span.rt-cell',
      h('span.rt-kana', kana),
      h('span.rt-sps', sp.all.map(r => h('span.rt-sp' + (r === sp.hep ? '.is-hep' : '') + (r === sp.kun ? '.is-kun' : '') + (r === 'n' && kana === 'ん' ? '.is-cond' : ''), r))),
    );
  };

  const groups = ROW_GROUPS.map(g => h('div.panel.rt-group', { dataset: { group: g.id } },
    h('h2.panel-title', t(g.kana, g.normal)),
    g.special === 'tsu' ? h('p.muted.small', t('つぎの もじの はじめの キーを 2かい うつよ（れい：きって → kitte）。xtu・ltu で ちいさい「っ」だけも うてるよ。', '次の文字の最初の子音を重ねます（例：きって → kitte）。xtu・ltu で「っ」単独も入力できます。')) : null,
    g.special === 'n' ? h('p.muted.small', t('つぎが あ行・な行・や行 や さいごの ときは nn。つぎが ほかの もじなら n 1かいでも OK（れい：みかん → mikann、てんき → tenki）。', '次が母音・な行・や行・語末なら nn。それ以外の前は n 1回でもOK（例：てんき → tenki）。')) : null,
    h('div.rt-rows', g.rows.map(r => h('button.rt-row', {
      type: 'button', dataset: { row: r.id },
      'aria-label': t(`${r.kana} の ぎょうを れんしゅう`, `「${r.kana}」の行を練習`),
      onclick: () => practice(r.id),
    }, h('span.rt-head', h('span.rt-head-k', r.kana), h('span.rt-go', icon('play', 14), t('れんしゅう', '練習'))), r.k.map(cell)))),
  ));

  const el = h('section.romajitable',
    screenHead(t('ローマじ ひょう', 'ローマ字表'), { sub: t('どの うちかたでも せいかいだよ。ぎょうを おすと すぐ れんしゅう できるよ', 'どの綴りでも正解になります。行を押すとすぐ練習できます') }),
    h('div.rt-legend.panel',
      h('span.rt-sp.is-hep', 'shi'), ' ', t('ヘボンしき', 'ヘボン式'), '　',
      h('span.rt-sp.is-kun', 'si'), ' ', t('くんれいしき', '訓令式'), '　',
      h('span.rt-sp', 'ci'), ' ', t('ほかにも うてる', 'ほかの綴り'), '　',
      h('span.muted.small', t('いまの ガイド： ', '現在のガイド表示：') + (style === 'kunrei' ? t('くんれいしき', '訓令式') : t('ヘボンしき', 'ヘボン式'))),
      ' ', h('a.small', { href: '#/settings' }, t('かえる', '変更')),
    ),
    groups,
  );
  return { el, title: t('ローマじ ひょう', 'ローマ字表') };
}
