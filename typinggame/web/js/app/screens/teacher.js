// 先生のダッシュボード：生徒の れんしゅうの様子・CSV・授業用リンク（かだい）づくりと結果。
import { h, fmtInt } from '../dom.js';
import { t, GRADES, gradeLabel } from '../text.js';
import { api, post, currentUser, isOnline, refreshMe } from '../api.js';
import { screenHead, button, toast, dialog, segmented } from '../ui.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';
import { lessons } from '../words.js';
import { download, toCsv, minutes, fmtDate } from '../school.js';
import { TASK_MODES, taskModeName } from '../playsrc.js';

const errBox = () => h('p.form-error', { role: 'alert' });
const field = (label, input, hint = '') => h('label.field', h('span.field-label', label), input, hint ? h('span.field-hint', hint) : null);
const taskUrl = (id) => `${location.origin}${location.pathname}#/task?id=${id}`;
const copy = (txt) => navigator.clipboard?.writeText(txt).then(() => toast(t('コピーしたよ', 'コピーしました')), () => toast(txt));

/** 14日分の れんしゅう時間の小さな棒 */
function spark(days) {
  const max = Math.max(...days, 60000);
  return h('span.spark', { 'aria-hidden': 'true' }, days.map(ms => h('span.spark-bar', { style: { height: Math.max(ms ? 8 : 2, Math.round(ms / max * 100)) + '%' } })));
}

/** 「表示,よみ」または「よみ」を 1 行に 1 つ */
export function parseWordLines(text) {
  return String(text || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean).map(line => {
    const m = /^(.+?)[,，、\t](.+)$/.exec(line);
    return m ? { t: m[1].trim(), k: m[2].trim() } : { k: line };
  });
}

export default async function teacher(params) {
  if (isOnline() === null) await refreshMe();
  const el = h('section.teacher');
  if (!currentUser()) { go('account'); return { el, title: '' }; }
  let data;
  try { data = await api('class/dashboard?id=' + encodeURIComponent(params.id || '')); }
  catch (e) {
    el.append(screenHead(t('クラス', 'クラス'), { back: 'classes' }), h('div.notice.notice-warn', icon('x', 20), h('p', e.message)));
    return { el, title: t('クラス', 'クラス') };
  }
  const allLessons = await lessons();

  function render() {
    const c = data.class;
    const codeEl = h('p.code-mid.mono#class-code', c.code.slice(0, 4) + '-' + c.code.slice(4));
    el.replaceChildren(
      screenHead(c.name, { back: 'classes', sub: gradeLabel(c.grade, true) + ' ・ ' + t(`${data.students.length}にん`, `生徒 ${data.students.length}人`) }),
      h('div.teacher-top',
        h('div.panel.stack.teacher-code',
          h('h2.panel-title', icon('key', 20), t('さんかコード', '参加コード')),
          codeEl,
          h('p.small.muted', t('こどもたちは マイページの「クラス」で この コードを いれるよ', '生徒はマイページの「クラス」でこのコードを入力します')),
          h('div.row',
            button(t('コピー', 'コピー'), { kind: 'ghost', size: 'sm', icon: 'copy', onclick: () => copy(c.code) }),
            button(t('コードを かえる', 'コードを変更'), { kind: 'ghost', size: 'sm', onclick: async () => {
              const ok = await dialog({ title: t('コードを かえる？', '参加コードを変更しますか？'), body: t('いまの コードでは はいれなくなるよ（はいっている こは そのまま）', '今のコードでは参加できなくなります（参加済みの生徒はそのまま）'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('かえる', '変更'), kind: 'primary', value: true }] });
              if (!ok) return;
              try { data.class = (await post('class/code', { id: c.id })).class; render(); } catch (x) { toast(x.message, 'bad'); }
            } }),
          ),
        ),
        h('div.panel.stack.teacher-sum',
          h('h2.panel-title', icon('clock', 20), t('こんしゅう', '今週')),
          h('p.teacher-big.num#week-min', String(minutes(data.students.reduce((a, s) => a + s.weekMs, 0))), h('span.small', t(' ぷん', ' 分'))),
          h('p.small.muted', t(`れんしゅう した こ ${data.students.filter(s => s.weekMs > 0).length}/${data.students.length}にん`, `練習した生徒 ${data.students.filter(s => s.weekMs > 0).length}/${data.students.length}人`)),
        ),
      ),
      studentsPanel(),
      taskForm(),
      tasksPanel(),
      h('div.row.row-end', button(t('クラスを けす', 'クラスを削除'), { kind: 'danger', attrs: { id: 'class-delete' }, onclick: async () => {
        const ok = await dialog({ title: t('クラスを けす？', 'クラスを削除しますか？'), body: t('かだいと その けっかも きえるよ。もとに もどせないよ。', '課題と結果も消えます。元に戻せません。'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('けす', '削除'), kind: 'primary', value: true }] });
        if (!ok) return;
        try { await post('class/delete', { id: c.id }); toast(t('けしたよ', '削除しました')); go('classes'); } catch (x) { toast(x.message, 'bad'); }
      } })),
    );
  }

  async function reload() {
    try { data = await api('class/dashboard?id=' + encodeURIComponent(data.class.id)); render(); } catch (x) { toast(x.message, 'bad'); }
  }

  function csvStudents() {
    const rows = [['ニックネーム', 'ユーザーID', '学年', '最後の練習', '練習時間(分)', '回数', '最高(打/分)', '平均正確さ(%)', '今週(分)', '苦手キー', ...data.days.map(d => d.slice(5))]];
    for (const s of data.students) rows.push([s.nick, s.loginId, gradeLabel(s.grade), s.last ? new Date(s.last).toLocaleString('ja-JP') : '', minutes(s.totalMs), s.plays, s.bestCpm, s.acc ?? '', minutes(s.weekMs), s.weak.join(' '), ...s.days.map(minutes)]);
    download(`${data.class.name}_練習_${new Date().toISOString().slice(0, 10)}.csv`, new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' }));
  }

  function studentsPanel() {
    const sts = data.students;
    return h('div.panel.stack',
      h('div.row.panel-head', h('h2.panel-title.grow', icon('user', 20), t('せいと', '生徒')),
        button(t('CSV ダウンロード', 'CSVダウンロード'), { kind: 'soft', size: 'sm', icon: 'copy', attrs: { id: 'csv-students', disabled: !sts.length }, onclick: csvStudents })),
      sts.length ? h('div.table-wrap', h('table.table.teacher-table',
        h('thead', h('tr', h('th', t('なまえ', '名前')), h('th', t('ID', 'ID')), h('th', t('さいご', '最後の練習')), h('th.r', t('じかん', '合計(分)')), h('th.r', t('かいすう', '回数')), h('th.r', t('さいこう', '最高 打/分')), h('th.r', t('せいかく', '正確さ')), h('th.r', t('こんしゅう', '今週(分)')), h('th', t('2しゅうかん', '2週間')), h('th', t('にがて', '苦手キー')), h('th', ''))),
        h('tbody', sts.map(s => h('tr', { dataset: { uid: s.uid } },
          h('td', h('strong', s.nick), ' ', h('span.chip', gradeLabel(s.grade))),
          h('td.mono.small', s.loginId),
          h('td.small', fmtDate(s.last)),
          h('td.r.num', String(minutes(s.totalMs))),
          h('td.r.num', fmtInt(s.plays)),
          h('td.r.num', fmtInt(s.bestCpm)),
          h('td.r.num', s.acc == null ? '―' : s.acc + '%'),
          h('td.r.num', String(minutes(s.weekMs))),
          h('td', spark(s.days)),
          h('td', s.weak.length ? s.weak.map(k => h('span.kbd', k.toUpperCase())) : h('span.muted', '―')),
          h('td', button(t('はずす', '外す'), { kind: 'danger', size: 'sm', onclick: async () => {
            const ok = await dialog({ title: t(`${s.nick} さんを はずす？`, `${s.nick}さんをクラスから外しますか？`), body: t('また さんかコードで はいれるよ', '参加コードでまた参加できます'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('はずす', '外す'), kind: 'primary', value: true }] });
            if (!ok) return;
            try { await post('class/remove', { id: data.class.id, uid: s.uid }); reload(); } catch (x) { toast(x.message, 'bad'); }
          } })),
        ))))) : h('p.muted.small', t('まだ だれも はいっていないよ。さんかコードを おしえてね', 'まだ生徒がいません。参加コードを伝えてください')),
      h('p.small.muted', t('じかん・かいすうは ログインして あそんだ ぶんだけ かぞえるよ', '時間・回数はログインして遊んだ分だけ記録されます')),
    );
  }

  function taskForm() {
    let mode = 'practice', lang = 'ja';
    const title = h('input.input#task-title', { maxlength: 20, placeholder: t('きょうの しゅくだい', '今日の練習') });
    const grade = h('select.input#task-grade', GRADES.map(g => h('option', { value: g.g, selected: g.g === data.class.grade }, g.long)));
    const mins = h('select.input#task-minutes', [1, 2, 3, 5, 10, 15, 20, 30, 45].map(m => h('option', { value: m, selected: m === 5 }, t(`${m}ぷん`, `${m}分`))));
    const lessonSel = h('select.input#task-lesson', allLessons.map(l => h('option', { value: l.id }, l.title)));
    const words = h('textarea.input#task-words', { rows: 6, placeholder: t('1ぎょうに 1つ。「ひょうじ,よみ」か「よみ」\n犬,いぬ\nねこ', '1行に1つ。「表示,よみ」または「よみ」\n犬,いぬ\nねこ') });
    const lessonBox = field(t('レッスン', 'レッスン'), lessonSel);
    const wordsBox = field(t('ことば（100こまで）', '単語リスト（100個まで）'), words, t('にほんごは よみを ひらがなで。えいごは そのまま', '日本語はよみをひらがなで、英語はそのまま'));
    const paintMode = () => { lessonBox.style.display = mode === 'lesson' ? '' : 'none'; wordsBox.style.display = mode === 'custom' ? '' : 'none'; };
    const err = errBox();
    const out = h('div.task-made');
    const mk = button(t('リンクを つくる', 'リンクを作る'), { kind: 'primary', type: 'submit', icon: 'flag', attrs: { id: 'task-create' } });
    const form = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const body = { cls: data.class.id, mode, lang, grade: Number(grade.value), minutes: Number(mins.value), title: title.value.trim() };
        if (mode === 'lesson') body.lesson = lessonSel.value;
        if (mode === 'custom') {
          body.words = parseWordLines(words.value);
          if (!body.words.length || body.words.length > 100) { err.textContent = t('ことばは 1〜100こ いれてね', '単語を1〜100個入力してください'); words.focus(); return; }
        }
        mk.disabled = true;
        try {
          const r = await post('task/create', body);
          data.tasks.unshift({ ...r.task, results: [] });
          render();
          const box = el.querySelector('.task-made');
          box?.replaceChildren(madeLink(r.task));
          box?.scrollIntoView({ block: 'center' });
        } catch (x) { err.textContent = x.message; }
        finally { mk.disabled = false; }
      },
    },
    field(t('だいめい（なくても いいよ）', '題名（省略可）'), title),
    h('p.field-label', t('なにを する？', '内容')),
    segmented('tmode', Object.keys(TASK_MODES).map(id => ({ id, label: taskModeName(id) })), mode, v => { mode = v; paintMode(); }, { label: t('ないよう', '内容') }),
    h('p.field-label', t('ことば', '言語')),
    segmented('tlang', [{ id: 'ja', label: t('にほんご', '日本語') }, { id: 'en', label: t('えいご', '英語') }], lang, v => { lang = v; }, { label: t('ことば', '言語') }),
    h('div.class-create-row', field(t('がくねん', '学年'), grade), field(t('じかん', '時間'), mins)),
    lessonBox, wordsBox, err, mk);
    paintMode();
    return h('div.panel.stack', h('h2.panel-title', icon('flag', 20), t('じゅぎょうよう リンクを つくる', '授業用リンクを作る')),
      h('p.small.muted', t('リンクを ひらいた こは、きめた じかんだけ おなじ ないようを あそぶよ。じかんが きたら じどうで おわって、けっかが ここに とどくよ。', 'リンクを開いた生徒は、決めた時間だけ同じ内容を練習します。時間になると自動で終わり、結果がここに届きます。')),
      form, out);
  }

  function madeLink(tk) {
    const url = taskUrl(tk.id);
    return h('div.notice.task-link', icon('check', 20), h('div.grow',
      h('p', h('strong', t('リンクが できたよ', 'リンクを作成しました'))),
      h('p.mono.small.task-url#task-url', url),
      h('div.row', button(t('コピー', 'コピー'), { kind: 'primary', size: 'sm', icon: 'copy', onclick: () => copy(url) }),
        h('a.btn.btn-ghost.btn-sm', { href: '#/task?id=' + tk.id }, t('ためしに ひらく', '試しに開く')))));
  }

  function tasksPanel() {
    const n = data.students.length;
    return h('div.panel.stack', h('h2.panel-title', icon('book', 20), t('かだいと けっか', '課題と結果')),
      data.tasks.length ? h('ul.task-list', data.tasks.map(tk => h('li.task-item', { dataset: { id: tk.id } },
        h('details',
          h('summary',
            h('span.task-title', tk.title || taskModeName(tk.mode)),
            h('span.chip', taskModeName(tk.mode)), h('span.chip', tk.lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')), h('span.chip', t(`${tk.minutes}ぷん`, `${tk.minutes}分`)),
            h('span.task-count.num', t(`${tk.results.length}/${n}にん`, `${tk.results.length}/${n}人`))),
          h('div.stack.task-body',
            h('p.mono.small.task-url', taskUrl(tk.id)),
            h('div.row',
              button(t('リンクを コピー', 'リンクをコピー'), { kind: 'ghost', size: 'sm', icon: 'copy', onclick: () => copy(taskUrl(tk.id)) }),
              button('CSV', { kind: 'ghost', size: 'sm', onclick: () => download(`${tk.title || tk.mode}_${tk.id}.csv`, new Blob([toCsv([['ニックネーム', 'スコア', '打/分', '正確さ(%)', '回数', '時刻'], ...tk.results.map(r => [r.nick, r.score, r.cpm, r.acc, r.tries, new Date(r.at).toLocaleString('ja-JP')])])], { type: 'text/csv;charset=utf-8' })) }),
              button(t('けす', '削除'), { kind: 'danger', size: 'sm', onclick: async () => {
                const ok = await dialog({ title: t('かだいを けす？', '課題を削除しますか？'), body: t('リンクは つかえなくなるよ', 'リンクは使えなくなります'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('けす', '削除'), kind: 'primary', value: true }] });
                if (!ok) return;
                try { await post('task/delete', { id: tk.id }); data.tasks = data.tasks.filter(x => x.id !== tk.id); render(); } catch (x) { toast(x.message, 'bad'); }
              } })),
            tk.results.length ? h('table.table.task-results', h('thead', h('tr', h('th', t('なまえ', '名前')), h('th.r', t('スコア', 'スコア')), h('th.r', t('1ぷん', '打/分')), h('th.r', t('せいかく', '正確さ')), h('th.r', t('かいすう', '回数')))),
              h('tbody', tk.results.map(r => h('tr', h('td', r.nick), h('td.r.num', fmtInt(r.score)), h('td.r.num', fmtInt(r.cpm)), h('td.r.num', r.acc + '%'), h('td.r.num', String(r.tries))))))
              : h('p.muted.small', t('まだ だれも おわっていないよ', 'まだ誰も終えていません')),
            n ? h('p.small.muted', t('まだの こ：', '未提出：') + (data.students.filter(s => !tk.results.some(r => r.uid === s.uid)).map(s => s.nick).join('、') || t('なし', 'なし'))) : null,
          ),
        )))) : h('p.muted.small', t('まだ かだいは ないよ', 'まだ課題はありません')),
      h('div.row', button(t('さいしんに する', '最新にする'), { kind: 'ghost', size: 'sm', onclick: reload })));
  }

  render();
  return { el, title: data.class.name };
}
