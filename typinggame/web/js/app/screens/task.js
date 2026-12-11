// 授業用リンク（#/task?id=XXXX）：先生がきめた内容を、きめた時間だけ。おわると先生に結果がとどく。
import { h, fmtInt } from '../dom.js';
import { get, update } from '../store.js';
import { t, gradeLabel } from '../text.js';
import { isOnline, refreshMe } from '../api.js';
import { screenHead, button, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { icon, mascot } from '../mascot.js';
import { go } from '../router.js';
import { loadTask, rememberTask, taskModeName } from '../playsrc.js';

export default async function task(params) {
  if (isOnline() === null) await refreshMe();
  const el = h('section.task');
  let x;
  rememberTask(null);   // ログインしなおしたかもしれないので 毎回よみなおす
  try { x = await loadTask(params.id); }
  catch (e) {
    el.append(screenHead(t('かだい', '課題'), { back: get().profile.grade ? 'menu' : 'start' }),
      h('div.notice.notice-warn', icon('wifi', 20), h('p', e.code === 'not-found' || e.status === 404 ? t('この リンクの かだいは みつからないよ。せんせいに きいてね', 'この課題は見つかりません。先生に確認してください') : e.message)));
    return { el, title: t('かだい', '課題') };
  }
  const tk = x.task;
  rememberTask(x);
  // はじめての端末でも そのまま あそべるように（学年・ことばは かだいに合わせる）
  if (!get().profile.grade) update(s => { s.profile.grade = tk.grade; });
  if (get().profile.lang !== tk.lang && tk.mode !== 'lesson') update(s => { s.profile.lang = tk.lang; });

  const roleNote = {
    member: [icon('check', 20), t('おわると せんせいに けっかが とどくよ', '終わると結果が先生に届きます')],
    teacher: [icon('user', 20), t('せんせいの ためしプレイだよ（けっかは とどかないよ）', '先生の試しプレイです（結果は送信されません）')],
    other: [icon('book', 20), t('この クラスに はいっていないので、れんしゅう だけだよ。マイページで さんかコードを いれてね', 'このクラスに参加していないため練習のみです。マイページで参加コードを入力してください')],
    guest: [icon('book', 20), t('ログインしていないので、れんしゅう だけだよ。', 'ログインしていないため練習のみです。'), ' ', h('a', { href: '#/account' }, t('ログイン', 'ログイン'))],
  }[x.role] || [];

  el.append(
    screenHead(tk.title || taskModeName(tk.mode), { back: get().profile.grade ? 'menu' : 'start', sub: tk.cls.name + ' ・ ' + gradeLabel(tk.cls.grade, true) }),
    ...(likelyNoKeyboard() ? [keyboardNotice()] : []),
    h('div.panel.stack.task-intro',
      h('div.row', mascot({ avatar: get().profile.avatar, face: 'happy', size: 72 }),
        h('div', h('h2.panel-title', icon('flag', 20), t('せんせいからの かだい', '先生からの課題')),
          h('div.row.task-chips', h('span.chip.chip-accent', taskModeName(tk.mode)), h('span.chip', tk.lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')),
            h('span.chip', gradeLabel(tk.grade)), h('span.chip', icon('clock', 14), t(` ${tk.minutes}ぷん`, ` ${tk.minutes}分`))))),
      h('p', t(`${tk.minutes}ぷん たつと じどうで おわるよ。スペースキーで はじめよう！`, `${tk.minutes}分たつと自動で終わります。スペースキーで開始！`)),
      h('div.notice.task-role', { dataset: { role: x.role } }, ...roleNote),
      x.mine ? h('p.small.muted', t(`これまでの ベスト ${fmtInt(x.mine.score)}（${x.mine.tries}かい）`, `これまでのベスト ${fmtInt(x.mine.score)}（${x.mine.tries}回）`)) : null,
      button(t('はじめる', 'はじめる'), { kind: 'primary', size: 'lg', icon: 'play', attrs: { id: 'task-go', 'data-autofocus': '' }, onclick: () => go('play', { mode: 'task', id: tk.id }) }),
    ),
  );
  return { el, title: tk.title || t('かだい', '課題') };
}
