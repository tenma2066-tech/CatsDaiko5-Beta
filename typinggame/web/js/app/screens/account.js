// アカウント：ログイン（パスキー／ログインコード＋合言葉／復活用コード）・新しく作る・マイページ。
import { h, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, GRADES, gradeLabel } from '../text.js';
import { api, post, currentUser, setUser, isOnline, refreshMe } from '../api.js';
import { createPasskey, loginPasskey, passkeySupported, conditionalSupported, passkeyMessage } from '../passkey.js';
import { applyUserToProfile, syncNow, syncStatus, onSync } from '../sync.js';
import { screenHead, segmented, button, toast, dialog } from '../ui.js';
import { icon, mascot } from '../mascot.js';
import {  } from '../router.js';

function field(label, input, hint = '') {
  return h('label.field', h('span.field-label', label), input, hint ? h('span.field-hint', hint) : null);
}
function gradeSelect(value) {
  return h('select.input', { name: 'grade' }, GRADES.map(g => h('option', { value: g.g, selected: g.g === value }, g.long)));
}
const errBox = () => h('p.form-error', { role: 'alert' });
function busy(btn, on) { btn.disabled = on; btn.setAttribute('aria-busy', String(on)); }

export default async function account(params) {
  if (isOnline() === null) await refreshMe();
  const el = h('section.acct');
  let abort = null; // 自動入力のパスキー待ち
  const stopConditional = () => { try { abort?.abort(); } catch { /* noop */ } abort = null; };

  function offlineNote() {
    return isOnline() === false
      ? h('div.notice.notice-warn', icon('wifi', 20), h('p', t('いまは サーバーに つながらないよ。とうろく しなくても「おためし」で ぜんぶ あそべるよ。きろくは この きかいに のこるよ。', 'サーバーに接続できません。登録しなくても「おためし」ですべて遊べます。記録はこの端末に保存されます。')))
      : null;
  }

  /* ---------- 共通：ログインできた ---------- */
  function signedIn(user, msg) {
    setUser(user);
    applyUserToProfile(user);
    toast(msg || t(`ようこそ、${user.nick} さん！`, `ようこそ、${user.nick}さん`), 'good');
    render('me');
  }

  /* ---------- ログイン ---------- */
  function loginView() {
    const code = h('input.input.input-code#login-code', { inputmode: 'numeric', autocomplete: 'username webauthn', maxlength: 6, pattern: '[0-9]{6}', placeholder: '000000', 'aria-describedby': 'login-hint' });
    const pass = h('input.input#login-pass', { type: 'password', autocomplete: 'current-password', maxlength: 32 });
    const err = errBox();
    const submit = button(t('ログイン', 'ログイン'), { kind: 'primary', size: 'lg', type: 'submit', attrs: { id: 'login-submit' } });
    const form = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const c = code.value.replace(/\D/g, '');
        if (c.length !== 6) { err.textContent = t('ログインコードは 6けたの すうじだよ', 'ログインコードは6桁の数字です'); code.focus(); return; }
        if (!pass.value) { err.textContent = t('あいことばを いれてね', '合言葉を入力してください'); pass.focus(); return; }
        busy(submit, true);
        try { stopConditional(); const r = await post('login/code', { code: c, pass: pass.value }); signedIn(r.user); }
        catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    field(t('ログインコード（6けた）', 'ログインコード（6桁）'), code),
    field(t('あいことば', '合言葉'), pass),
    err, submit);

    const pkErr = errBox();
    const pkBtn = button(t('パスキーで ログイン', 'パスキーでログイン'), {
      kind: 'primary', size: 'lg', icon: 'passkey', attrs: { id: 'pk-login' },
      onclick: async () => {
        pkErr.textContent = '';
        stopConditional();
        busy(pkBtn, true);
        try { const r = await loginPasskey(); signedIn(r.user); }
        catch (x) { pkErr.textContent = x.name ? passkeyMessage(x) : x.message; startConditional(code); }
        finally { busy(pkBtn, false); }
      },
    });
    pkBtn.classList.add('btn-block');
    const pk = passkeySupported()
      ? h('div.panel.passkey-hero',
        h('h2.panel-title', icon('passkey', 22), t('いちばん かんたん', 'いちばん簡単')),
        h('p.muted.small', t('ゆびや かお、この きかいの ロックで ログインできるよ。', '指紋・顔認証・端末のロックでログインできます。')),
        pkBtn, pkErr)
      : h('div.notice', icon('passkey', 20), h('p', t('この ブラウザでは パスキーが つかえないよ。ログインコードと あいことばで ログインしてね。', 'このブラウザではパスキーが使えません。ログインコードと合言葉でログインしてください。')));
    startConditional(code);
    return h('div.stack',
      pk,
      h('div.panel', h('h2.panel-title', icon('key', 20), t('ログインコードで ログイン', 'ログインコードでログイン')), form,
        h('p.small.muted#login-hint', t('ログインコードを わすれたら、おうちの ひとに メモを みてもらおう。', 'ログインコードは作成時に表示された6桁の数字です。')),
        h('div.row', h('button.btn.btn-ghost.btn-sm', { type: 'button', onclick: () => render('recover') }, t('ふっかつようコードを つかう', '復活用コードを使う')))),
    );
  }

  async function startConditional(codeInput) {
    stopConditional();
    if (!(await conditionalSupported())) return;
    const ctrl = new AbortController();
    abort = ctrl;
    try {
      const r = await loginPasskey({ conditional: true, signal: ctrl.signal });
      if (abort === ctrl) signedIn(r.user);
    } catch { /* 取り消し・未選択 */ }
  }

  /* ---------- 新しく作る ---------- */
  function signupView() {
    const s = get();
    const nick = h('input.input#su-nick', { maxlength: 12, autocomplete: 'nickname', value: s.profile.name || '' });
    const grade = gradeSelect(s.profile.grade || 1);
    const pass = h('input.input#su-pass', { type: 'password', autocomplete: 'new-password', minlength: 4, maxlength: 32 });
    const err = errBox();
    const submit = button(t('アカウントを つくる', 'アカウントを作る'), { kind: 'primary', size: 'lg', type: 'submit', attrs: { id: 'su-submit' } });
    return h('div.panel', h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const p = pass.value;
        if (!nick.value.trim()) { err.textContent = t('なまえを いれてね', 'ニックネームを入力してください'); nick.focus(); return; }
        if (p.length < 4 || p.length > 32) { err.textContent = t('あいことばは 4〜32もじに してね', '合言葉は4〜32文字にしてください'); pass.focus(); return; }
        busy(submit, true);
        try {
          stopConditional();
          const r = await post('signup', { nick: nick.value.trim(), grade: Number(grade.value), pass: p });
          setUser(r.user); applyUserToProfile(r.user);
          render('memo', { user: r.user, recovery: r.recovery, fresh: true });
        } catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    h('h2.panel-title', icon('user', 20), t('あたらしく つくる', '新規作成')),
    h('p.muted.small', t('ほんとうの なまえや でんわばんごうは いれないでね。', '本名や電話番号は入れないでください。')),
    field(t('ニックネーム（12もじまで）', 'ニックネーム（12文字まで）'), nick),
    field(t('がくねん', '学年'), grade),
    field(t('あいことば（4〜32もじ）', '合言葉（4〜32文字）'), pass, t('じぶんだけが わかる ことばに してね', '自分だけが分かる言葉にしてください')),
    err, submit));
  }

  /* ---------- メモ（ログインコード・復活用コード） ---------- */
  function memoView({ user, recovery, fresh }) {
    const ok = h('input#memo-ok', { type: 'checkbox' });
    const next = button(t('つぎへ', '次へ'), { kind: 'primary', size: 'lg', attrs: { id: 'memo-next', disabled: true }, onclick: () => fresh ? render('passkey-offer') : render('me') });
    ok.addEventListener('change', () => { next.disabled = !ok.checked; });
    const copy = (txt) => navigator.clipboard?.writeText(txt).then(() => toast(t('コピーしたよ', 'コピーしました')), () => {});
    return h('div.panel.stack',
      h('div.row', mascot({ avatar: get().profile.avatar, face: 'wow', size: 64 }), h('h2.panel-title', t('メモしてね！', 'メモしてください！'))),
      h('div.memo',
        h('p.field-label', t('ログインコード', 'ログインコード')),
        h('p.code-big#memo-code', user.code),
        h('p.field-label', t('ふっかつようコード（いちどだけ でるよ）', '復活用コード（この1回だけ表示）')),
        h('p.code-mid#memo-recovery', recovery),
        h('div.row', button(t('コピー', 'コピー'), { kind: 'ghost', size: 'sm', icon: 'copy', onclick: () => copy(`ログインコード ${user.code} / ふっかつようコード ${recovery}`) })),
      ),
      h('p.small', t('ログインコード と あいことば で、ほかの きかいからも ログインできるよ。あいことばを わすれたら ふっかつようコードで もどせるよ。かみに かいて、おうちの ひとと いっしょに しまっておこう。', 'ログインコードと合言葉で他の端末からもログインできます。合言葉を忘れたときは復活用コードで再設定できます。紙に書いて保管してください。')),
      h('label.row', ok, h('span', t('メモしたよ', 'メモしました'))),
      next,
    );
  }

  /* ---------- パスキーをつくる案内 ---------- */
  function passkeyOfferView() {
    const err = errBox();
    const make = button(t('パスキーを つくる', 'パスキーを作る'), {
      kind: 'primary', size: 'lg', icon: 'passkey', attrs: { id: 'pk-create' },
      onclick: async () => {
        err.textContent = ''; busy(make, true);
        try { await createPasskey(); toast(t('パスキーを つくったよ！ つぎから かんたんに ログインできるよ', 'パスキーを作成しました'), 'good'); render('me'); }
        catch (x) { err.textContent = x.name ? passkeyMessage(x) : x.message; }
        finally { busy(make, false); }
      },
    });
    return h('div.panel.stack',
      h('h2.panel-title', icon('passkey', 22), t('パスキーを つくろう', 'パスキーを作りましょう')),
      h('p', t('パスキーが あると、つぎから ゆびや かお、きかいの ロックだけで ログインできるよ。あいことばを うたなくて いいよ。', 'パスキーがあれば、次回から指紋・顔認証・端末のロックだけでログインできます。')),
      passkeySupported() ? make : h('p.notice', t('この ブラウザでは つかえないよ', 'このブラウザでは使えません')),
      err,
      button(t('あとで', 'あとで'), { kind: 'ghost', onclick: () => render('me') }),
    );
  }

  /* ---------- 復活用コード ---------- */
  function recoverView() {
    const code = h('input.input.input-code#rc-code', { inputmode: 'numeric', maxlength: 6, autocomplete: 'username', placeholder: '000000' });
    const rec = h('input.input#rc-rec', { maxlength: 24, autocomplete: 'off', placeholder: 'ABCD EFGH …' });
    const pass = h('input.input#rc-pass', { type: 'password', autocomplete: 'new-password', maxlength: 32 });
    const err = errBox();
    const submit = button(t('あいことばを つくりなおす', '合言葉を再設定'), { kind: 'primary', type: 'submit' });
    return h('div.panel', h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        if (pass.value.length < 4) { err.textContent = t('あたらしい あいことばは 4もじ いじょう', '新しい合言葉は4文字以上'); return; }
        busy(submit, true);
        try {
          const r = await post('login/recover', { code: code.value.replace(/\D/g, ''), recovery: rec.value, newPass: pass.value });
          setUser(r.user); applyUserToProfile(r.user);
          render('memo', { user: r.user, recovery: r.recovery, fresh: false });
        } catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    h('h2.panel-title', icon('key', 20), t('ふっかつようコードで もどす', '復活用コードで復旧')),
    field(t('ログインコード', 'ログインコード'), code),
    field(t('ふっかつようコード（16もじ）', '復活用コード（16文字）'), rec),
    field(t('あたらしい あいことば', '新しい合言葉'), pass),
    err, submit,
    h('button.btn.btn-ghost.btn-sm', { type: 'button', onclick: () => render('login') }, t('もどる', '戻る'))));
  }

  /* ---------- マイページ ---------- */
  async function meView() {
    const u = currentUser();
    if (!u) return loginView();
    const nick = h('input.input#me-nick', { maxlength: 12, value: u.nick });
    const grade = gradeSelect(u.grade || get().profile.grade || 1);
    const err = errBox();
    const save = button(t('ほぞん', '保存'), { kind: 'primary', type: 'submit' });
    const profile = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = ''; busy(save, true);
        try {
          const r = await post('profile', { nick: nick.value.trim(), grade: Number(grade.value) });
          setUser(r.user); applyUserToProfile(r.user); toast(t('ほぞんしたよ', '保存しました'), 'good');
        } catch (x) { err.textContent = x.message; }
        finally { busy(save, false); }
      },
    }, field(t('ニックネーム', 'ニックネーム'), nick), field(t('がくねん', '学年'), grade), err, save);

    const pkList = h('ul.pk-list');
    const pkErr = errBox();
    async function loadKeys() {
      try {
        const r = await api('passkey/list');
        pkList.replaceChildren(...(r.keys.length ? r.keys.map((k, i) => h('li.pk-item',
          icon('passkey', 20),
          h('span.grow', h('strong', t('パスキー ', 'パスキー ') + (i + 1)), h('br'),
            h('span.muted', t('つくった ひ ', '作成 ') + new Date(k.created).toLocaleDateString('ja-JP') + (k.lastUsed ? ' ・ ' + t('さいごに つかった ひ ', '最終使用 ') + new Date(k.lastUsed).toLocaleDateString('ja-JP') : ''))),
          button(t('けす', '削除'), {
            kind: 'danger', size: 'sm', onclick: async () => {
              const ok = await dialog({ title: t('パスキーを けす？', 'パスキーを削除しますか？'), body: t('この パスキーでは ログインできなくなるよ。', 'このパスキーではログインできなくなります。'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('けす', '削除'), kind: 'primary', value: true }] });
              if (!ok) return;
              try { await post('passkey/delete', { id: k.id }); loadKeys(); } catch (x) { pkErr.textContent = x.message; }
            },
          }))) : [h('li.muted.small', t('まだ ないよ', 'まだありません'))]));
      } catch (x) { pkErr.textContent = x.message; }
    }
    loadKeys();
    const add = button(t('パスキーを ついか', 'パスキーを追加'), {
      kind: 'soft', icon: 'passkey', onclick: async () => {
        pkErr.textContent = '';
        try { await createPasskey(); toast(t('パスキーを つくったよ', 'パスキーを作成しました'), 'good'); loadKeys(); }
        catch (x) { pkErr.textContent = x.name ? passkeyMessage(x) : x.message; }
      },
    });

    const syncLine = h('p.small.muted');
    const paintSync = (st = syncStatus()) => {
      syncLine.textContent = {
        idle: '', syncing: t('どうき ちゅう…', '同期中…'), ok: t('きろくは サーバーに ほぞん されているよ', '記録はサーバーに保存されています'),
        error: t('どうき できなかったよ', '同期できませんでした'), offline: t('いまは どうき できないよ', '今は同期できません'),
      }[st] || '';
    };
    paintSync();
    const off = onSync(paintSync);
    cleanup.push(off);

    const st = get().stats;
    return h('div.stack',
      h('div.panel',
        h('div.row', mascot({ avatar: get().profile.avatar, face: 'happy', size: 72 }),
          h('div', h('h2.panel-title', u.nick), h('p.muted.small', gradeLabel(u.grade, true) + ' ・ ' + t('ログインコード ', 'ログインコード ')), h('p.code-mid#me-code', u.code))),
        h('p.small.muted', t(`これまで ${st.plays}かい あそんで、${fmtInt(st.keys)}かい うったよ`, `プレイ ${st.plays}回・${fmtInt(st.keys)}打鍵`)),
      ),
      h('div.panel', h('h2.panel-title', icon('user', 20), t('プロフィール', 'プロフィール')), profile),
      h('div.panel', h('h2.panel-title', icon('passkey', 20), t('パスキー', 'パスキー')), pkList, pkErr, passkeySupported() ? h('div.row', add) : null),
      h('div.panel', h('h2.panel-title', icon('wifi', 20), t('きろくの どうき', '記録の同期')), syncLine,
        h('div.row', button(t('いま どうきする', '今すぐ同期'), { kind: 'ghost', onclick: () => syncNow() }))),
      h('div.row.row-end', button(t('ログアウト', 'ログアウト'), {
        kind: 'danger', attrs: { id: 'logout' }, onclick: async () => {
          try { await post('logout'); } catch { /* オフラインでも端末は抜ける */ }
          setUser(null); toast(t('ログアウトしたよ', 'ログアウトしました')); render('login');
        },
      })),
    );
  }

  const cleanup = [];
  let tab = currentUser() ? 'me' : (['login', 'signup', 'recover'].includes(params.tab) ? params.tab : 'login');

  async function render(view, data) {
    stopConditional();
    tab = view;
    const u = currentUser();
    let body;
    if (view === 'memo') body = memoView(data);
    else if (view === 'passkey-offer') body = passkeyOfferView();
    else if (view === 'recover') body = recoverView();
    else if (u || view === 'me') body = await meView();
    else if (view === 'signup') body = signupView();
    else body = loginView();
    const tabs = !u && ['login', 'signup'].includes(view)
      ? h('div.acct-tabs', segmented('acct', [{ id: 'login', label: t('ログイン', 'ログイン') }, { id: 'signup', label: t('あたらしく つくる', '新規作成') }], view, v => render(v)))
      : null;
    el.replaceChildren(
      screenHead(u ? t('マイページ', 'マイページ') : t('アカウント', 'アカウント'), {
        back: get().profile.grade ? 'menu' : 'start',
        sub: u ? '' : t('とうろく しなくても あそべるよ。とうろくすると ランキングと たいせんの なまえ、べつの きかいへの ひきつぎが できるよ。', '登録しなくても遊べます。登録するとランキング参加や、別の端末への引き継ぎができます。'),
      }),
      ...[offlineNote(), tabs, body].filter(Boolean),
    );
    el.querySelector('input')?.focus({ preventScroll: true });
  }
  await render(tab);
  return { el, title: t('アカウント', 'アカウント'), destroy() { stopConditional(); cleanup.forEach(f => f()); } };
}
