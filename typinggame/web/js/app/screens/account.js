// アカウント：ログイン（ユーザーID＋パスワード／パスキー／復活用コード）・新しく作る・マイページ。
import { h, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, GRADES, gradeLabel } from '../text.js';
import { api, post, currentUser, setUser, isOnline, refreshMe } from '../api.js';
import { createPasskey, loginPasskey, passkeySupported, conditionalSupported, passkeyMessage } from '../passkey.js';
import { applyUserToProfile, syncNow, syncStatus, onSync } from '../sync.js';
import { screenHead, segmented, button, toast, dialog } from '../ui.js';
import { icon, mascot } from '../mascot.js';
import { myPagePanels } from '../mypage.js';

function field(label, input, hint = '') {
  return h('label.field', h('span.field-label', label), input, hint ? h('span.field-hint', hint) : null);
}
function gradeSelect(value) {
  return h('select.input', { name: 'grade' }, GRADES.map(g => h('option', { value: g.g, selected: g.g === value }, g.long)));
}
const errBox = () => h('p.form-error', { role: 'alert' });

/* ---------- ユーザーID・パスワード（きまりは サーバーと同じ。最後は サーバーが決める） ---------- */
const normId = (v) => String(v || '').normalize('NFKC').trim().toLowerCase();
function idProblem(id) {
  if (!/^[a-z0-9_]{3,16}$/.test(id)) return t('ユーザーIDは 3〜16もじの えいすうじ（a〜z・0〜9・_）に してね', 'ユーザーIDは3〜16文字の半角英数字（a〜z・0〜9・_）にしてください');
  if (/[0-9]{6,}/.test(id.replace(/_/g, ''))) return t('でんわばんごうみたいな すうじは ユーザーIDに しないでね', '電話番号のような数字はユーザーIDに使えません');
  return '';
}
const WEAK = ['12345678', '123456789', '1234567890', '87654321', '11111111', '00000000', 'password', 'password1', 'password123', 'qwerty123', 'qwertyui', 'abcd1234', 'abc12345', 'iloveyou', '1q2w3e4r'];
function passProblem(p, id, p2) {
  const n = [...p.normalize('NFKC')].length;
  if (n < 8 || n > 64) return t('パスワードは 8〜64もじに してね', 'パスワードは8〜64文字にしてください');
  const low = p.normalize('NFKC').toLowerCase();
  if (id && low === id) return t('ユーザーIDと おなじ パスワードは つかえないよ', 'ユーザーIDと同じパスワードは使えません');
  if (WEAK.includes(low) || /^(.)\1+$/u.test(p)) return t('その パスワードは かんたんすぎるよ', 'そのパスワードは簡単すぎます');
  if (p2 !== undefined && p !== p2) return t('2つの パスワードが ちがうよ。おなじ ものを いれてね', '確認用のパスワードが一致しません');
  return '';
}
/** 0=よわい 1=ふつう 2=つよい（めやす） */
function strength(p) {
  const n = [...p].length;
  if (n < 8) return -1;
  const kinds = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^a-zA-Z0-9]/].filter(r => r.test(p)).length;
  if (WEAK.includes(p.toLowerCase()) || /^(.)\1+$/u.test(p)) return 0;
  if (n >= 12 && kinds >= 2) return 2;
  if (n >= 10 || kinds >= 3) return 1;
  return kinds >= 2 ? 1 : 0;
}
/** パスワードの入力欄（みせる／かくす ボタンつき） */
function passInput(id, { autocomplete = 'current-password' } = {}) {
  const input = h(`input.input#${id}`, { type: 'password', autocomplete, maxlength: 64, autocapitalize: 'off', spellcheck: 'false' });
  const toggle = h('button.btn.btn-ghost.btn-sm.pass-toggle', {
    type: 'button', 'aria-pressed': 'false', 'aria-controls': id, dataset: { for: id },
    onclick: (e) => {
      e.preventDefault();
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      toggle.setAttribute('aria-pressed', String(show));
      toggle.textContent = show ? t('かくす', '隠す') : t('みせる', '表示');
    },
  }, t('みせる', '表示'));
  return { input, el: h('div.pass-wrap', input, toggle) };
}
/** つよさの めやす（入力のたびに かわる） */
function strengthHint(input) {
  const out = h('span.field-hint.pass-strength', { 'aria-live': 'polite' });
  const paint = () => {
    const s = strength(input.value);
    out.dataset.level = String(s);
    out.textContent = s < 0 ? t('8もじ いじょう。えいじと すうじを まぜると つよくなるよ', '8文字以上。英字・数字・記号を混ぜると強くなります')
      : t('つよさ：', '強さ：') + [t('よわい', '弱い'), t('ふつう', '普通'), t('つよい', '強い')][s];
  };
  input.addEventListener('input', paint); paint();
  return out;
}
function idInput(id, value = '') {
  return h(`input.input.input-id#${id}`, { maxlength: 16, autocomplete: 'username', autocapitalize: 'off', spellcheck: 'false', inputmode: 'email', value, placeholder: 'taro_123' });
}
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
    const id = idInput('login-id');
    id.setAttribute('autocomplete', 'username webauthn');
    const pass = passInput('login-pass');
    const err = errBox();
    const submit = button(t('ログイン', 'ログイン'), { kind: 'primary', size: 'lg', type: 'submit', attrs: { id: 'login-submit' } });
    const form = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const lid = normId(id.value);
        if (!lid) { err.textContent = t('ユーザーIDを いれてね', 'ユーザーIDを入力してください'); id.focus(); return; }
        if (!pass.input.value) { err.textContent = t('パスワードを いれてね', 'パスワードを入力してください'); pass.input.focus(); return; }
        busy(submit, true);
        try { stopConditional(); const r = await post('login', { loginId: lid, pass: pass.input.value }); signedIn(r.user); }
        catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    field(t('ユーザーID', 'ユーザーID'), id),
    field(t('パスワード', 'パスワード'), pass.el),
    err, submit,
    h('div.row', h('button.btn.btn-ghost.btn-sm#forgot', { type: 'button', onclick: () => render('recover') }, t('パスワードを わすれたとき', 'パスワードを忘れたとき'))));

    const pkErr = errBox();
    const pkBtn = button(t('パスキーで ログイン', 'パスキーでログイン'), {
      kind: 'soft', icon: 'passkey', attrs: { id: 'pk-login' },
      onclick: async () => {
        pkErr.textContent = '';
        stopConditional();
        busy(pkBtn, true);
        try { const r = await loginPasskey(); signedIn(r.user); }
        catch (x) { pkErr.textContent = x.name ? passkeyMessage(x) : x.message; startConditional(); }
        finally { busy(pkBtn, false); }
      },
    });
    pkBtn.classList.add('btn-block');
    const pk = passkeySupported()
      ? h('div.panel',
        h('h2.panel-title', icon('passkey', 20), t('パスキーで ログイン', 'パスキーでログイン')),
        h('p.muted.small', t('パスキーを つくってあれば、ゆびや かお、この きかいの ロックだけで ログインできるよ。', 'パスキーを作成済みなら、指紋・顔認証・端末のロックだけでログインできます。')),
        pkBtn, pkErr)
      : null;
    startConditional();
    return h('div.stack',
      h('div.panel', h('h2.panel-title', icon('key', 20), t('ユーザーIDで ログイン', 'ユーザーIDでログイン')), form),
      pk,
    );
  }

  async function startConditional() {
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
    const id = idInput('su-id');
    const nick = h('input.input#su-nick', { maxlength: 12, autocomplete: 'nickname', value: s.profile.name || '' });
    const grade = gradeSelect(s.profile.grade || 1);
    const pass = passInput('su-pass', { autocomplete: 'new-password' });
    const pass2 = passInput('su-pass2', { autocomplete: 'new-password' });
    const err = errBox();
    const submit = button(t('アカウントを つくる', 'アカウントを作る'), { kind: 'primary', size: 'lg', type: 'submit', attrs: { id: 'su-submit' } });
    return h('div.panel', h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const lid = normId(id.value);
        const bad = (msg, el) => { err.textContent = msg; el.focus(); };
        const ip = idProblem(lid);
        if (ip) return bad(ip, id);
        if (!nick.value.trim()) return bad(t('ニックネームを いれてね', 'ニックネームを入力してください'), nick);
        const pp = passProblem(pass.input.value, lid, pass2.input.value);
        if (pp) return bad(pp, pass.input.value === pass2.input.value || passProblem(pass.input.value, lid) ? pass.input : pass2.input);
        busy(submit, true);
        try {
          stopConditional();
          const r = await post('signup', { loginId: lid, nick: nick.value.trim(), grade: Number(grade.value), pass: pass.input.value });
          setUser(r.user); applyUserToProfile(r.user);
          render('memo', { user: r.user, recovery: r.recovery, fresh: true });
        } catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    h('h2.panel-title', icon('user', 20), t('あたらしく つくる', '新規作成')),
    h('p.muted.small', t('ほんとうの なまえや でんわばんごうは いれないでね。', '本名や電話番号は入れないでください。')),
    field(t('ユーザーID（ログインに つかうよ）', 'ユーザーID（ログイン用）'), id, t('3〜16もじ。a〜z・0〜9・_ が つかえるよ。ほかの ひとには みえないよ', '3〜16文字・半角英数字と _ 。他の人には表示されません')),
    field(t('ニックネーム（12もじまで）', 'ニックネーム（12文字まで）'), nick, t('ランキングや たいせんで みんなに みえる なまえだよ', 'ランキングや対戦で表示される名前です')),
    field(t('がくねん', '学年'), grade),
    field(t('パスワード（8〜64もじ）', 'パスワード（8〜64文字）'), pass.el, strengthHint(pass.input)),
    field(t('パスワード（もういちど）', 'パスワード（確認）'), pass2.el),
    err, submit));
  }

  /* ---------- メモ（ユーザーID・復活用コード） ---------- */
  function memoView({ user, recovery, fresh }) {
    const ok = h('input#memo-ok', { type: 'checkbox' });
    const next = button(t('つぎへ', '次へ'), { kind: 'primary', size: 'lg', attrs: { id: 'memo-next', disabled: true }, onclick: () => fresh ? render('passkey-offer') : render('me') });
    ok.addEventListener('change', () => { next.disabled = !ok.checked; });
    const copy = (txt) => navigator.clipboard?.writeText(txt).then(() => toast(t('コピーしたよ', 'コピーしました')), () => {});
    return h('div.panel.stack',
      h('div.row', mascot({ avatar: get().profile.avatar, face: 'wow', size: 64 }), h('h2.panel-title', t('メモしてね！', 'メモしてください！'))),
      h('div.memo',
        h('p.field-label', t('ユーザーID', 'ユーザーID')),
        h('p.code-mid#memo-id', user.loginId),
        h('p.field-label', t('ふっかつようコード（いちどだけ でるよ）', '復活用コード（この1回だけ表示）')),
        h('p.code-mid#memo-recovery', recovery),
        h('div.row', button(t('コピー', 'コピー'), { kind: 'ghost', size: 'sm', icon: 'copy', onclick: () => copy(`ユーザーID ${user.loginId} / ふっかつようコード ${recovery}`) })),
      ),
      h('p.small', t('ふっかつようコードは パスワードを わすれたとき ように つかうよ。メモしてね。かみに かいて、おうちの ひとと いっしょに しまっておこう。', '復活用コードはパスワードを忘れたとき用です。メモしてください。紙に書いて保管しましょう。')),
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
      h('p', t('パスキーが あると、つぎから ゆびや かお、きかいの ロックだけで ログインできるよ。パスワードを うたなくて いいよ。', 'パスキーがあれば、次回から指紋・顔認証・端末のロックだけでログインできます。')),
      passkeySupported() ? make : h('p.notice', t('この ブラウザでは つかえないよ', 'このブラウザでは使えません')),
      err,
      button(t('あとで', 'あとで'), { kind: 'ghost', onclick: () => render('me') }),
    );
  }

  /* ---------- 復活用コード ---------- */
  function recoverView() {
    const id = idInput('rc-id');
    const rec = h('input.input#rc-rec', { maxlength: 24, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', placeholder: 'ABCD EFGH …' });
    const pass = passInput('rc-pass', { autocomplete: 'new-password' });
    const pass2 = passInput('rc-pass2', { autocomplete: 'new-password' });
    const err = errBox();
    const submit = button(t('パスワードを つくりなおす', 'パスワードを再設定'), { kind: 'primary', type: 'submit', attrs: { id: 'rc-submit' } });
    return h('div.panel', h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const lid = normId(id.value);
        if (!lid) { err.textContent = t('ユーザーIDを いれてね', 'ユーザーIDを入力してください'); id.focus(); return; }
        if (rec.value.replace(/[^0-9a-z]/gi, '').length !== 16) { err.textContent = t('ふっかつようコードは 16もじだよ', '復活用コードは16文字です'); rec.focus(); return; }
        const pp = passProblem(pass.input.value, lid, pass2.input.value);
        if (pp) { err.textContent = pp; pass.input.focus(); return; }
        busy(submit, true);
        try {
          const r = await post('login/recover', { loginId: lid, recovery: rec.value, newPass: pass.input.value });
          setUser(r.user); applyUserToProfile(r.user);
          render('memo', { user: r.user, recovery: r.recovery, fresh: false });
        } catch (x) { err.textContent = x.message; }
        finally { busy(submit, false); }
      },
    },
    h('h2.panel-title', icon('key', 20), t('パスワードを わすれたとき', 'パスワードを忘れたとき')),
    h('p.muted.small', t('ユーザーIDと ふっかつようコードで、あたらしい パスワードに できるよ。ほかの きかいの ログインは きれるよ。', 'ユーザーIDと復活用コードで新しいパスワードを設定できます。他の端末のログインは解除されます。')),
    field(t('ユーザーID', 'ユーザーID'), id),
    field(t('ふっかつようコード（16もじ）', '復活用コード（16文字）'), rec),
    field(t('あたらしい パスワード（8〜64もじ）', '新しいパスワード（8〜64文字）'), pass.el, strengthHint(pass.input)),
    field(t('あたらしい パスワード（もういちど）', '新しいパスワード（確認）'), pass2.el),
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

    const cur = passInput('pw-cur');
    const np = passInput('pw-new', { autocomplete: 'new-password' });
    const np2 = passInput('pw-new2', { autocomplete: 'new-password' });
    const pwErr = errBox();
    const pwBtn = button(t('パスワードを かえる', 'パスワードを変更'), { kind: 'primary', type: 'submit', attrs: { id: 'pw-submit' } });
    const pwForm = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); pwErr.textContent = '';
        if (!cur.input.value) { pwErr.textContent = t('いまの パスワードを いれてね', '現在のパスワードを入力してください'); cur.input.focus(); return; }
        const pp = passProblem(np.input.value, u.loginId, np2.input.value);
        if (pp) { pwErr.textContent = pp; np.input.focus(); return; }
        busy(pwBtn, true);
        try {
          const r = await post('password', { pass: cur.input.value, newPass: np.input.value });
          setUser(r.user);
          [cur, np, np2].forEach(x => { x.input.value = ''; });
          np.input.dispatchEvent(new Event('input'));
          toast(t('パスワードを かえたよ', 'パスワードを変更しました'), 'good');
        } catch (x) { pwErr.textContent = x.message; }
        finally { busy(pwBtn, false); }
      },
    },
    h('input', { type: 'text', autocomplete: 'username', value: u.loginId, hidden: true, readonly: true, 'aria-hidden': 'true', tabindex: '-1' }),
    field(t('いまの パスワード', '現在のパスワード'), cur.el),
    field(t('あたらしい パスワード（8〜64もじ）', '新しいパスワード（8〜64文字）'), np.el, strengthHint(np.input)),
    field(t('あたらしい パスワード（もういちど）', '新しいパスワード（確認）'), np2.el),
    h('p.small.muted', t('かえると、ほかの きかいの ログインは きれるよ。', '変更すると、他の端末のログインは解除されます。')),
    pwErr, pwBtn);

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
          h('div', h('h2.panel-title', u.nick), h('p.muted.small', gradeLabel(u.grade, true)), h('p.small', t('ユーザーID ', 'ユーザーID '), h('strong.mono#me-id', u.loginId)))),
        h('p.small.muted', t(`これまで ${st.plays}かい あそんで、${fmtInt(st.keys)}かい うったよ`, `プレイ ${st.plays}回・${fmtInt(st.keys)}打鍵`)),
      ),
      h('div.panel', h('h2.panel-title', icon('user', 20), t('プロフィール', 'プロフィール')), profile),
      h('div.panel', h('h2.panel-title', icon('key', 20), t('パスワードを かえる', 'パスワードの変更')), pwForm),
      h('div.panel', h('h2.panel-title', icon('passkey', 20), t('パスキー', 'パスキー')), pkList, pkErr, passkeySupported() ? h('div.row', add) : null),
      h('div.panel', h('h2.panel-title', icon('wifi', 20), t('きろくの どうき', '記録の同期')), syncLine,
        h('div.row', button(t('いま どうきする', '今すぐ同期'), { kind: 'ghost', onclick: () => syncNow() }))),
      ...myPagePanels(u, { onDeleted: () => render('login') }),   // クラス・データ・アカウントを けす（mypage.js）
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
        back: get().profile.grade ? 'auto' : 'start',
        sub: u ? '' : t('とうろく しなくても あそべるよ。とうろくすると ランキングと たいせんの なまえ、べつの きかいへの ひきつぎが できるよ。', '登録しなくても遊べます。登録するとランキング参加や、別の端末への引き継ぎができます。'),
      }),
      ...[offlineNote(), tabs, body].filter(Boolean),
    );
    el.querySelector('input')?.focus({ preventScroll: true });
  }
  await render(tab);
  return { el, title: t('アカウント', 'アカウント'), destroy() { stopConditional(); cleanup.forEach(f => f()); } };
}
