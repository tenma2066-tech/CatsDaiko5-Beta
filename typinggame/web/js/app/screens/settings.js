// 設定：見た目（テーマ・明るさ・文字の大きさ・コントラスト）・音・ガイド・ローマ字の表記。
import { h } from '../dom.js';
import { get, update, resetAll } from '../store.js';
import { t } from '../text.js';
import { THEMES } from '../theme.js';
import { screenHead, segmented, toggle, button, dialog, toast, glassPick } from '../ui.js';
import { chosenGlass, chooseGlass, recommendedGlass } from '../glass.js';
import { icon } from '../mascot.js';
import { sfx } from '../audio.js';
import { go } from '../router.js';

export default function settings() {
  const el = h('section.settings');
  const set = (fn) => update(s => fn(s.settings));

  function paint() {
    const st = get().settings;
    const themeBtns = THEMES.map(th => h('button.theme-pv', {
      type: 'button', role: 'radio', 'aria-checked': String(st.theme === th.id), dataset: { pv: th.id },
      onclick: () => { sfx.click(); set(x => { x.theme = th.id; }); paint(); },
    }, h('span', t(th.kana, th.normal)),
      h('span.sw-dots', ...(th.id === 'pop' ? ['#FF6B3D', '#FFC23D', '#2EC4B6'] : th.id === 'std' ? ['#2563EB', '#10B39B', '#F5A524'] : th.id === 'sty' ? ['#00E5FF', '#FF3DCB', '#B8FF3D'] : ['#FF6B3D', '#2563EB', '#00E5FF']).map(c => h('i', { style: { background: c } })))));

    el.replaceChildren(
      screenHead(t('せってい', '設定'), { back: get().profile.grade ? 'auto' : 'start' }),
      h('div.panel',
        h('h2.panel-title', icon('star', 20), t('みため', '見た目')),
        h('div.set-row', h('div.theme-previews', { role: 'radiogroup', 'aria-label': t('テーマ', 'テーマ') }, themeBtns)),
        h('p.muted.small', t('「じどう」は がくねんで かわるよ（1〜3ねん ポップ、4〜6ねん スタンダード、ちゅうがく〜 スタイリッシュ）', '「自動」は学年で切り替わります（小1〜3 ポップ／小4〜6 スタンダード／中学以上 スタイリッシュ）')),
        h('div.set-row.set-row-glass', h('span.set-label', t('ひょうじ', '表示')), glassPick(chosenGlass() || recommendedGlass(), v => chooseGlass(v), { recommend: recommendedGlass() })),
        h('div.set-row', h('span.set-label', t('あかるさ', '明るさ')),
          segmented('scheme', [{ id: 'dark', label: t('ふかい いろ', 'ディープ') }, { id: 'light', label: t('あかるい', 'ライト') }], st.scheme === 'light' ? 'light' : 'dark', v => set(x => { x.scheme = v; }))),
        h('div.set-row', h('span.set-label', t('もじの おおきさ', '文字の大きさ')),
          segmented('fs', [{ id: 's', label: t('ちいさい', '小') }, { id: 'm', label: t('ふつう', '中') }, { id: 'l', label: t('おおきい', '大') }, { id: 'xl', label: t('とても おおきい', '特大') }], st.fontSize, v => set(x => { x.fontSize = v; }))),
        toggle(t('くっきり みやすく', 'ハイコントラスト'), st.contrast, v => set(x => { x.contrast = v; }), { hint: t('いろの ちがいを はっきりさせる', '色の差をはっきりさせます') }),
        toggle(t('うごきを へらす', '動きを減らす'), st.motion === false, v => set(x => { x.motion = !v; }), { hint: t('アニメーションを すくなくする', 'アニメーションを控えめにします') }),
      ),
      h('div.panel',
        h('h2.panel-title', icon('sound', 20), t('おと', '音')),
        toggle(t('こうかおん', '効果音'), st.sound, v => set(x => { x.sound = v; })),
        h('div.set-row', h('label.set-label', { for: 'vol' }, t('おとの おおきさ', '音量')),
          h('input#vol', { type: 'range', min: 0, max: 1, step: 0.1, value: st.volume, oninput: (e) => set(x => { x.volume = Number(e.target.value); }), onchange: () => sfx.word() })),
      ),
      h('div.panel',
        h('h2.panel-title', icon('key', 20), t('れんしゅうの ガイド', '練習ガイド')),
        toggle(t('キーボードと ゆびの ガイド', 'キーボードと指のガイド'), st.guide, v => set(x => { x.guide = v; })),
        toggle(t('ローマじの ガイド', 'ローマ字ガイド'), st.romaji, v => set(x => { x.romaji = v; }), { hint: t('かなの したに うちかたを だす', 'かなの下に打ち方を表示') }),
        h('div.set-row', h('span.set-label', t('ローマじの かきかた', 'ローマ字の表記')),
          segmented('style', [{ id: 'hepburn', label: 'shi・chi・tsu' }, { id: 'kunrei', label: 'si・ti・tu' }], st.style, v => set(x => { x.style = v; }))),
        h('p.muted.small', t('どちらの うちかたでも せいかいに なるよ。ガイドの ひょうじだけ かわるよ。', 'どちらの打ち方でも正解になります。ガイドの表示だけが変わります。')),
      ),
      h('div.panel',
        h('h2.panel-title', icon('x', 20), t('きろくを けす', '記録の削除')),
        h('p.muted.small', t('この きかいの きろくを ぜんぶ けすよ。', 'この端末の記録をすべて消します。')),
        h('div.row', button(t('ぜんぶ けす', 'すべて消す'), {
          kind: 'danger', onclick: async () => {
            const ok = await dialog({ title: t('ほんとうに けす？', '本当に消しますか？'), body: t('スタンプや バッジも きえるよ。', 'スタンプやバッジも消えます。'), actions: [{ label: t('やめる', 'キャンセル'), kind: 'ghost', value: false }, { label: t('けす', '消す'), kind: 'primary', value: true }] });
            if (ok) { resetAll(); toast(t('けしたよ', '削除しました')); go('start'); }
          },
        })),
      ),
    );
  }
  paint();
  return { el, title: t('せってい', '設定') };
}
