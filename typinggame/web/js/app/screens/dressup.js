// キーピーの きせかえ：うった文字で ふえる アイテムを えらぶ。そだち（5だん）も ここで見る。
import { h, put, fmtInt } from '../dom.js';
import { get, update } from '../store.js';
import { t } from '../text.js';
import { screenHead, segmented, toast } from '../ui.js';
import { icon, AVATARS } from '../mascot.js';
import { sfx } from '../audio.js';
import { keepy, itemPreview, ITEMS, SLOTS, STAGES, stageFor, savedLook } from '../looks.js';
import { grantTitles, titleById, titleName, selectedTitle } from '../titles.js';

export default function dressup(params) {
  let slot = SLOTS.some(x => x.id === params.slot) ? params.slot : 'hat';
  const preview = h('div.du-preview');
  const stageBox = h('div.du-stage');
  const grid = h('div.du-grid', { role: 'radiogroup' });
  const tabs = h('div.du-tabs');

  function paintPreview() {
    const s = get();
    const m = keepy({ me: true, face: 'happy', size: 200, label: t('いまの キーピー', '今のキーピー') });
    m.classList.add('mascot-bob');
    const ti = selectedTitle(s);
    put(preview, m, ti ? h('p.title-tag', { dataset: { tier: ti.tier } }, icon('medal', 14), titleName(ti)) : null);
    const keys = s.stats.keys || 0;
    const st = stageFor(keys);
    const next = STAGES[st];
    const cur = STAGES[st - 1];
    const pct = next ? Math.min(1, (keys - cur.need) / (next.need - cur.need)) : 1;
    put(stageBox, 
      h('div.du-stage-steps', { 'aria-hidden': 'true' }, STAGES.map((x, i) => h('span' + (i < st ? '.is-on' : ''), t(x.kana, x.normal)))),
      h('p.du-stage-now', t('いまは ', '今は ') , h('b', t(cur.kana, cur.normal)), t(' の キーピー', ' のキーピー')),
      h('div.meter', { role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(pct * 100), 'aria-label': t('つぎの そだちまで', '次の成長まで') }, h('span', { style: { width: (pct * 100).toFixed(1) + '%' } })),
      h('p.muted.small', next
        ? t(`あと ${fmtInt(next.need - keys)}かい うつと「${next.kana}」に そだつよ`, `あと${fmtInt(next.need - keys)}打で「${next.normal}」に成長`)
        : t('さいごまで そだったよ！ おめでとう！', '最後まで成長しました！')),
      h('p.muted.small', t('ぜんぶで ', '合計 ') + fmtInt(keys) + t(' かい うったよ', ' 打')),
    );
  }

  function choose(slotId, id) {
    const before = savedLook();
    update(s => {
      if (slotId === 'base') { s.profile.avatar = id; s.look = { ...(s.look || {}), color: '' }; }
      else s.look = { ...(s.look && typeof s.look === 'object' ? s.look : {}), [slotId]: before[slotId] === id ? '' : id };
      const got = grantTitles(s);
      got.forEach(g => setTimeout(() => { sfx.stamp(); toast(t('しょうごう ゲット！ ', '称号獲得！ ') + titleName(titleById(g)), 'good'); }, 200));
    });
    sfx.click();
    paint();
  }

  function paintGrid() {
    const s = get();
    const keys = s.stats.keys || 0;
    const look = savedLook(s);
    const btns = [];
    const sel = (on) => ({ role: 'radio', 'aria-checked': String(on) });
    if (slot === 'color') {
      AVATARS.forEach((a, i) => {
        const on = !look.color && (s.profile.avatar || 0) === i;
        btns.push(h('button.du-item', { type: 'button', ...sel(on), dataset: { item: 'base' + i }, onclick: () => choose('base', i) },
          keepy({ avatar: i, look: { ...look, color: '', hat: '', acc: '', bg: '' }, face: 'idle', size: 64 }), h('span.du-name', a.name)));
      });
    } else {
      btns.push(h('button.du-item.du-none', { type: 'button', ...sel(!look[slot]), dataset: { item: 'none' }, onclick: () => { if (look[slot]) choose(slot, look[slot]); } },
        h('span.du-none-ic', icon('x', 28)), h('span.du-name', t('なし', 'なし'))));
    }
    for (const it of ITEMS.filter(x => x.slot === slot)) {
      const open = it.need <= keys;
      const on = look[slot] === it.id;
      btns.push(h('button.du-item' + (open ? '' : '.is-locked'), {
        type: 'button', ...sel(on), dataset: { item: it.id }, disabled: !open,
        'aria-label': open ? t(it.kana, it.normal) : t(`${it.kana}（あと ${it.need - keys}うち）`, `${it.normal}（あと${it.need - keys}打）`),
        onclick: open ? () => choose(slot, it.id) : null,
      }, itemPreview(it, { avatar: s.profile.avatar || 0, stage: look.stage }),
      h('span.du-name', open ? t(it.kana, it.normal) : '？？？'),
      open ? null : h('span.du-lock', icon('key', 12), t(`あと ${fmtInt(it.need - keys)}`, `あと${fmtInt(it.need - keys)}`))));
    }
    put(grid, ...btns);
    grid.setAttribute('aria-label', t(SLOTS.find(x => x.id === slot).kana, SLOTS.find(x => x.id === slot).normal));
  }

  function paint() { paintPreview(); paintGrid(); }

  const keys = get().stats.keys || 0;
  const owned = ITEMS.filter(x => x.need <= keys).length;
  tabs.appendChild(segmented('slot', SLOTS.map(x => ({ id: x.id, label: t(x.kana, x.normal) })), slot, v => { slot = v; paintGrid(); }, { label: t('しゅるい', '種類') }));
  paint();

  const el = h('section.dressup',
    screenHead(t('キーピーの きせかえ', 'キーピーの着せ替え'), { sub: t('たくさん うつと アイテムが ふえて、キーピーが そだつよ', 'たくさん打つとアイテムが増え、キーピーが成長します') }),
    h('div.du-layout',
      h('div.panel.du-left', preview, stageBox, h('a.sublink.small', { href: '#/titles' }, icon('medal', 18), t('しょうごうを えらぶ', '称号を選ぶ'))),
      h('div.panel.du-right',
        h('h2.panel-title', icon('star', 20), t('アイテム', 'アイテム'), h('span.chip.chip-accent', `${owned} / ${ITEMS.length}`)),
        tabs, grid,
        h('p.muted.small', t('アイテムは うった かずで ふえるよ。おかねは かからないよ。', 'アイテムは打った数で増えます（お金はかかりません）。')),
      ),
    ),
  );
  return { el, title: t('きせかえ', '着せ替え') };
}
