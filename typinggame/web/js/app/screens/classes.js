// クラス：先生として つくる・ひらく ／ 生徒として 参加コードで はいる・ぬける。
import { h } from '../dom.js';
import { t, GRADES, gradeLabel } from '../text.js';
import { api, post, currentUser, isOnline, refreshMe } from '../api.js';
import { screenHead, button, toast, dialog } from '../ui.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';

const errBox = () => h('p.form-error', { role: 'alert' });
const field = (label, input, hint = '') => h('label.field', h('span.field-label', label), input, hint ? h('span.field-hint', hint) : null);

/** 参加コードを いれて クラスに はいる ＋ はいっている クラスの一覧（マイページにも出す） */
export function joinedPanel({ onChange } = {}) {
  const list = h('ul.class-list');
  const err = errBox();
  const code = h('input.input.input-code.class-code-in#class-join-code', { maxlength: 9, placeholder: 'ABCD-EFGH', autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', 'aria-label': t('さんかコード', '参加コード') });
  code.addEventListener('input', () => {
    const v = code.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8);
    code.value = v.length > 4 ? v.slice(0, 4) + '-' + v.slice(4) : v;
  });
  const go2 = button(t('はいる', '参加'), { kind: 'primary', type: 'submit', attrs: { id: 'class-join-go' } });
  async function load() {
    try {
      const r = await api('class/mine');
      list.replaceChildren(...(r.joined.length ? r.joined.map(c => h('li.class-item', { dataset: { id: c.id } },
        h('span.class-ic', icon('book', 20)),
        h('span.grow', h('strong', c.name), ' ', h('span.chip', gradeLabel(c.grade)), h('br'), h('span.small.muted', t(`${c.count}にん`, `${c.count}人`))),
        button(t('ぬける', '退出'), { kind: 'danger', size: 'sm', onclick: async () => {
          const ok = await dialog({ title: t('クラスを ぬける？', 'クラスを退出しますか？'), body: t(`「${c.name}」から ぬけるよ。また さんかコードで はいれるよ。`, `「${c.name}」を退出します。参加コードでまた入れます。`), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('ぬける', '退出'), kind: 'primary', value: true }] });
          if (!ok) return;
          try { await post('class/leave', { id: c.id }); toast(t('ぬけたよ', '退出しました')); load(); onChange?.(); } catch (x) { err.textContent = x.message; }
        } }))) : [h('li.muted.small', t('まだ クラスに はいっていないよ', 'まだクラスに参加していません'))]));
    } catch (x) { err.textContent = x.message; }
  }
  load();
  const form = h('form.stack', {
    onsubmit: async (e) => {
      e.preventDefault(); err.textContent = '';
      const v = code.value.replace(/[^A-Za-z0-9]/g, '');
      if (v.length !== 8) { err.textContent = t('さんかコードは 8もじだよ', '参加コードは8文字です'); code.focus(); return; }
      go2.disabled = true;
      try { const r = await post('class/join', { code: v }); code.value = ''; toast(t(`「${r.class.name}」に はいったよ！`, `「${r.class.name}」に参加しました`), 'good'); load(); onChange?.(); }
      catch (x) { err.textContent = x.message; }
      finally { go2.disabled = false; }
    },
  }, h('p.field-label', t('せんせいに もらった さんかコード（8もじ）', '先生から受け取った参加コード（8文字）')), h('div.row', code, go2), err);
  return h('div.panel.stack.class-joined', h('h2.panel-title', icon('book', 20), t('クラス', 'クラス')), list, form);
}

export default async function classes() {
  if (isOnline() === null) await refreshMe();
  const el = h('section.classes');
  const head = screenHead(t('クラス', 'クラス'), { sub: t('せんせいは クラスを つくって、みんなの れんしゅうを みられるよ', '先生はクラスを作って、生徒の練習の様子を見られます') });
  if (!currentUser()) {
    el.append(head, h('div.notice', icon('user', 22), h('p', t('クラスを つかうには ログインしてね。', 'クラスを使うにはログインしてください。'), ' ', h('a', { href: '#/account' }, t('ログイン', 'ログイン')))));
    return { el, title: t('クラス', 'クラス') };
  }
  const teachList = h('div.cards.class-cards');
  const err = errBox();
  async function loadTeach() {
    try {
      const r = await api('class/mine');
      teachList.replaceChildren(...(r.teaching.length ? r.teaching.map(c => h('button.card.class-card', { type: 'button', dataset: { id: c.id }, onclick: () => go('teacher', { id: c.id }) },
        h('span.card-ic', icon('user', 28)),
        h('span.card-body', h('span.card-title', c.name), h('span.card-desc', gradeLabel(c.grade, true) + ' ・ ' + t(`${c.count}にん`, `${c.count}人`))),
        h('span.card-badge.mono', c.code))) : [h('p.muted.small', t('まだ クラスは ないよ', 'まだクラスはありません'))]));
      createBox.style.display = r.teaching.length >= 5 ? 'none' : '';
    } catch (x) { err.textContent = x.message; }
  }
  const name = h('input.input#class-name', { maxlength: 20, placeholder: t('3ねん2くみ', '3年2組') });
  const grade = h('select.input#class-grade', GRADES.map(g => h('option', { value: g.g }, g.long)));
  const mk = button(t('クラスを つくる', 'クラスを作る'), { kind: 'primary', type: 'submit', icon: 'flag', attrs: { id: 'class-create' } });
  const createBox = h('form.stack.class-create', {
    onsubmit: async (e) => {
      e.preventDefault(); err.textContent = '';
      if (!name.value.trim()) { err.textContent = t('なまえを いれてね', 'クラス名を入力してください'); name.focus(); return; }
      mk.disabled = true;
      try { const r = await post('class/create', { name: name.value.trim(), grade: Number(grade.value) }); go('teacher', { id: r.class.id }); }
      catch (x) { err.textContent = x.message; }
      finally { mk.disabled = false; }
    },
  }, h('div.class-create-row', field(t('クラスの なまえ（20もじまで）', 'クラス名（20文字まで）'), name), field(t('がくねん', '学年'), grade)), mk);
  loadTeach();
  el.append(head,
    h('div.panel.stack',
      h('h2.panel-title', icon('user', 20), t('せんせいとして', '先生として')),
      h('p.small.muted', t('クラスを つくると さんかコードが でるよ。こどもたちは マイページで その コードを いれて はいるよ（5クラスまで・1クラス 60にんまで）。', 'クラスを作ると参加コードが発行されます。生徒はマイページでコードを入力して参加します（5クラスまで・1クラス60人まで）。')),
      teachList, createBox, err),
    joinedPanel(),
    h('div.menu-sub', h('a.sublink', { href: '#/classrank' }, icon('trophy', 20), t('クラスたいこう', 'クラス対抗'))),
  );
  return { el, title: t('クラス', 'クラス') };
}
