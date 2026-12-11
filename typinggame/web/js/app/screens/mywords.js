// じぶんの もんだい：単語リストを つくる・なおす・けす・あそぶ・かきだす・よみこむ。
import { h, put } from '../dom.js';
import { get } from '../store.js';
import { t } from '../text.js';
import { screenHead, segmented, button, dialog, toast } from '../ui.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';
import { sfx } from '../audio.js';
import {
  getLists, getList, saveList, deleteList, parseText, validateItems, toText,
  exportCode, exportText, importCode, MAX_LISTS, MAX_ITEMS,
} from '../mywords.js';

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t('コピーしたよ', 'コピーしました'), 'good'); return true; }
  catch { return false; }
}

export default function mywords(params) {
  const el = h('section.mywords');

  /* ---------- 一覧 ---------- */
  function showList() {
    const lists = getLists();
    const cards = lists.map(l => h('div.panel.mw-card', { dataset: { list: l.id } },
      h('div.mw-card-head',
        h('h2.mw-name', l.name),
        h('span.chip', l.lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')),
        h('span.chip', `${l.items.length}` + t('もん', '問')),
      ),
      h('p.mw-sample.muted.small', l.items.slice(0, 6).map(x => l.lang === 'en' ? x.w : x.t).join('・') + (l.items.length > 6 ? ' …' : '')),
      h('div.row.mw-play',
        button(t('れんしゅう', '練習'), { kind: 'primary', size: 'sm', icon: 'leaf', onclick: () => go('play', { mode: 'practice', list: l.id }), attrs: { dataset: { act: 'practice' } } }),
        button(t('タイムアタック', 'タイムアタック'), { kind: 'soft', size: 'sm', icon: 'clock', onclick: () => go('play', { mode: 'timeattack', list: l.id }), attrs: { dataset: { act: 'timeattack' } } }),
        button(t('おちもの', 'おちもの'), { kind: 'soft', size: 'sm', icon: 'drop', onclick: () => go('falling', { list: l.id }), attrs: { dataset: { act: 'falling' } } }),
      ),
      h('div.row.mw-tools',
        button(t('なおす', '編集'), { kind: 'ghost', size: 'sm', onclick: () => showEdit(l), attrs: { dataset: { act: 'edit' } } }),
        button(t('かきだす', '書き出す'), { kind: 'ghost', size: 'sm', icon: 'copy', onclick: () => showExport(l), attrs: { dataset: { act: 'export' } } }),
        button(t('けす', '削除'), {
          kind: 'danger', size: 'sm', attrs: { dataset: { act: 'delete' } }, onclick: async () => {
            const ok = await dialog({ title: t('この もんだいを けす？', 'この問題リストを削除しますか？'), body: l.name, actions: [{ label: t('やめる', 'キャンセル'), kind: 'ghost', value: false }, { label: t('けす', '削除'), kind: 'primary', value: true }] });
            if (ok) { deleteList(l.id); toast(t('けしたよ', '削除しました')); showList(); }
          },
        }),
      ),
    ));
    put(el, 
      screenHead(t('じぶんの もんだい', '自分の問題'), { sub: t('すきな ことばで れんしゅう できるよ', '好きな言葉で練習できます') }),
      h('div.row.mw-top',
        button(t('あたらしく つくる', '新しく作る'), { kind: 'primary', icon: 'star', onclick: () => showEdit(null), attrs: { id: 'mw-new', disabled: lists.length >= MAX_LISTS } }),
        button(t('コードから よみこむ', 'コードから読み込む'), { kind: 'ghost', icon: 'copy', onclick: () => showImport(), attrs: { id: 'mw-import' } }),
        h('span.muted.small', `${lists.length} / ${MAX_LISTS}`),
      ),
      lists.length ? h('div.mw-list', cards) : h('div.panel.mw-empty',
        h('p', t('まだ もんだいが ないよ。「あたらしく つくる」から つくってみよう！', 'まだ問題リストがありません。「新しく作る」から作ってみましょう。')),
        h('p.muted.small', t('れい： がっこう,がっこう ／ 学校,がっこう ／ apple,りんご', '例：学校,がっこう ／ apple,りんご'))),
    );
  }

  /* ---------- つくる・なおす ---------- */
  function showEdit(list, preset = null) {
    const src = preset || list;
    let lang = src ? src.lang : get().profile.lang;
    const name = h('input.input#mw-name', { type: 'text', maxlength: 20, value: src ? src.name : '', placeholder: t('なまえ（れい：さんすうの ことば）', '名前（例：理科の用語）') });
    const area = h('textarea.input.mw-text#mw-text', { rows: 12, spellcheck: 'false', autocapitalize: 'off' });
    area.value = src ? toText(src.items, src.lang) : '';
    const one1 = h('input.input#mw-one1', { type: 'text', maxlength: 40 });
    const one2 = h('input.input#mw-one2', { type: 'text', maxlength: 40 });
    const report = h('div.mw-report', { 'aria-live': 'polite' });
    const err = h('p.form-error', { role: 'alert' });
    const help = h('p.muted.small.mw-help');
    const langBox = h('div');

    function labels() {
      help.textContent = lang === 'en'
        ? t('1ぎょうに 1つ。「えいご,いみ」の じゅんで かいてね（いみは なくても OK）。れい： apple,りんご', '1行に1つ。「英単語,意味」の順（意味は省略可）。例：apple,りんご')
        : t('1ぎょうに 1つ。「ひょうじ,よみ」の じゅんで かいてね。ひらがなだけなら よみは いらないよ。れい： 学校,がっこう', '1行に1つ。「表示,よみ」の順。ひらがなだけなら よみは省略可。例：学校,がっこう');
      one1.placeholder = lang === 'en' ? 'word' : t('ひょうじ（れい：学校）', '表示（例：学校）');
      one2.placeholder = lang === 'en' ? t('いみ', '意味') : t('よみ（れい：がっこう）', 'よみ（例：がっこう）');
    }
    function check() {
      const items = parseText(area.value, lang);
      const v = validateItems(items, lang);
      put(report, 
        h('p.mw-count', icon('check', 16), ' ', t(`うてる もんだい ${v.items.length}こ`, `使える問題 ${v.items.length}問`), ` / ${MAX_ITEMS}`),
        v.errors.length ? h('ul.mw-errors', v.errors.slice(0, 8).map(e => h('li', e.text ? h('b', e.text) : null, e.text ? '：' : '', e.why))) : null,
        v.errors.length > 8 ? h('p.muted.small', t(`ほかにも ${v.errors.length - 8}こ`, `ほか${v.errors.length - 8}件`)) : null,
      );
      return v;
    }
    area.addEventListener('input', check);
    langBox.appendChild(segmented('mwlang', [{ id: 'ja', label: t('にほんご', '日本語') }, { id: 'en', label: t('えいご', '英語') }], lang, v => { lang = v; labels(); check(); }, { label: t('ことば', '言語') }));
    function addOne() {
      const a = one1.value.trim(), b = one2.value.trim();
      if (!a && !b) return;
      area.value = (area.value.trim() ? area.value.replace(/\s+$/, '') + '\n' : '') + (b ? `${a || b},${b}` : a);
      one1.value = ''; one2.value = ''; one1.focus(); check();
    }
    one2.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); addOne(); } });
    function save() {
      const r = saveList({ id: list?.id, name: name.value, lang, items: parseText(area.value, lang) });
      if (!r.ok) { err.textContent = r.why; return; }
      sfx.word();
      toast(r.errors.length ? t(`ほぞんしたよ（うてない ${r.errors.length}こは いれなかったよ）`, `保存しました（使えない${r.errors.length}件は除外）`) : t('ほぞんしたよ！', '保存しました'), 'good');
      showList();
    }
    labels(); check();
    put(el, 
      screenHead(list ? t('もんだいを なおす', '問題を編集') : t('もんだいを つくる', '問題を作る'), { back: 'mywords' }),
      h('div.panel.mw-edit',
        h('label.set-label', { for: 'mw-name' }, t('なまえ', '名前')), name,
        h('div.set-row', h('span.set-label', t('ことば', '言語')), langBox),
        h('div.mw-one', h('label.sr-only', { for: 'mw-one1' }, '1'), one1, h('label.sr-only', { for: 'mw-one2' }, '2'), one2,
          button(t('ついか', '追加'), { kind: 'soft', size: 'sm', onclick: addOne, attrs: { id: 'mw-add' } })),
        h('label.set-label', { for: 'mw-text' }, t('もんだい（まとめて はりつけ OK）', '問題（まとめて貼り付けOK）')), help, area,
        report, err,
        h('div.row',
          button(t('ほぞん', '保存'), { kind: 'primary', icon: 'check', onclick: save, attrs: { id: 'mw-save' } }),
          button(t('やめる', 'キャンセル'), { kind: 'ghost', onclick: () => showList() }),
        ),
      ),
    );
    name.focus();
  }

  /* ---------- かきだす ---------- */
  function showExport(l) {
    const code = exportCode(l), text = exportText(l);
    const codeBox = h('textarea.input.mw-code#mw-code', { rows: 3, readonly: true });
    codeBox.value = code;
    const textBox = h('textarea.input.mw-code', { rows: 6, readonly: true });
    textBox.value = text;
    dialog({
      title: t('もんだいを かきだす', '問題を書き出す'),
      body: h('div.stack',
        h('p.small', t('この コードを ともだちや せんせいに おくると、「コードから よみこむ」で つかえるよ。', 'このコードを共有すると「コードから読み込む」で取り込めます。')),
        codeBox, button(t('コードを コピー', 'コードをコピー'), { kind: 'soft', size: 'sm', icon: 'copy', onclick: () => copy(code) }),
        h('p.small', t('テキスト（1ぎょう 1もん）', 'テキスト（1行1問）')), textBox,
        button(t('テキストを コピー', 'テキストをコピー'), { kind: 'soft', size: 'sm', icon: 'copy', onclick: () => copy(text) }),
      ),
      actions: [{ label: t('とじる', '閉じる'), kind: 'primary', value: true }],
    });
  }

  /* ---------- よみこむ ---------- */
  function showImport() {
    const box = h('textarea.input.mw-code#mw-import-text', { rows: 5, placeholder: 'TGW1.…' });
    const err = h('p.form-error', { role: 'alert' });
    const read = () => {
      const r = importCode(box.value);
      if (!r || !r.items.length) { err.textContent = t('コードが よめなかったよ', 'コードを読み込めませんでした'); return; }
      dlgClose();
      showEdit(null, { name: r.name, lang: r.lang, items: r.items });
    };
    let dlgClose = () => {};
    const p = dialog({
      title: t('コードから よみこむ', 'コードから読み込む'),
      body: h('div.stack', h('p.small', t('かきだした コード（TGW1. で はじまる）を はりつけてね', '書き出したコード（TGW1. で始まる）を貼り付けてください')), box, err,
        button(t('よみこむ', '読み込む'), { kind: 'primary', icon: 'check', onclick: read, attrs: { id: 'mw-import-go' } })),
      actions: [{ label: t('やめる', 'キャンセル'), kind: 'ghost', value: false }],
    });
    dlgClose = () => { const d = document.querySelector('dialog.dlg'); if (d) { d.close(); d.remove(); } };
    p.then(() => {});
    setTimeout(() => box.focus(), 50);
  }

  if (params.edit) { const l = getList(params.edit); if (l) showEdit(l); else showList(); }
  else showList();
  return { el, title: t('じぶんの もんだい', '自分の問題') };
}
