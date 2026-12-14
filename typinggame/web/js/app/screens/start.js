// はじめの画面：学年・ことば・なまえ・キャラをえらぶ。
import { h, put } from '../dom.js';
import { get, update } from '../store.js';
import { mascot, AVATARS, icon } from '../mascot.js';
import { GRADES, t } from '../text.js';
import { segmented, button, glassPick } from '../ui.js';
import { chosenGlass, chooseGlass, recommendedGlass } from '../glass.js';
import { go } from '../router.js';
import { sfx } from '../audio.js';

export default function start() {
  const s = get();
  const first = !s.profile.grade;
  let grade = s.profile.grade || 0;
  let lang = s.profile.lang || 'ja';
  let avatar = s.profile.avatar || 0;

  const hero = mascot({ avatar, face: 'happy', size: 132 });
  hero.classList.add('mascot-bob');
  const heroBox = h('div.start-mascot', hero);

  const title = h('h1.start-title');
  const lead = h('p.start-lead');
  const gradeHead = h('h2.start-h');
  // ひょうじ（洗練／軽量）は いちばん 最初に えらぶ。えらぶと その場で 見た目が かわる
  const glassHead = h('h2.start-h');
  let glass = chosenGlass() || recommendedGlass();
  const glassBox = first ? glassPick(glass, v => { glass = v; chooseGlass(v); }, { recommend: recommendedGlass() }) : null;
  const langHead = h('h2.start-h');
  const nameHead = h('h2.start-h');
  const err = h('p.form-error', { role: 'alert' });

  const gradeBtns = GRADES.map(g => h('button.grade-btn', {
    type: 'button', role: 'radio', 'aria-checked': String(g.g === grade), dataset: { g: g.g, tone: g.g <= 3 ? 'pop' : g.g <= 6 ? 'std' : 'sty' },
    onclick: () => pickGrade(g.g),
  }, h('span.grade-pre', g.g <= 6 ? 'しょう' : ''), h('span.grade-num', g.g <= 6 ? String(g.g) : '中学〜'), h('span.grade-label', g.g <= 6 ? 'ねんせい' : 'おとなも OK')));
  const gradeGrid = h('div.grade-grid', { role: 'radiogroup', 'aria-label': 'がくねん' }, gradeBtns);

  function pickGrade(g) {
    grade = g; sfx.click(); err.textContent = '';
    gradeBtns.forEach(b => b.setAttribute('aria-checked', String(Number(b.dataset.g) === g)));
    // テーマをその場で切り替えて見せる
    update(x => { x.profile.grade = g; }, { touch: !first });
    paint();
    hero.classList.remove('mascot-jump'); void hero.getBoundingClientRect(); hero.classList.add('mascot-jump');
  }

  const langSeg = h('div.lang-pick');
  const nameInput = h('input.input#start-name', { type: 'text', maxlength: 12, autocomplete: 'nickname', value: s.profile.name || '', placeholder: '' });
  const avatarBtns = AVATARS.map((a, i) => h('button.av-btn', {
    type: 'button', role: 'radio', 'aria-checked': String(i === avatar), 'aria-label': a.name,
    onclick: () => {
      avatar = i; sfx.click();
      avatarBtns.forEach((b, j) => b.setAttribute('aria-checked', String(j === i)));
      heroBox.replaceChildren(Object.assign(mascot({ avatar, face: 'wink', size: 132 }), {}));
      heroBox.firstChild.classList.add('mascot-bob');
    },
  }, mascot({ avatar: i, face: 'idle', size: 48 })));

  const goBtn = h('div.start-go');

  function paint() {
    title.textContent = first ? t('ようこそ！', 'ようこそ！') : t('プロフィール', 'プロフィール');
    lead.textContent = first
      ? t('がくねんを えらぶと、あう ことばで れんしゅう できるよ。とうろく しなくても あそべるよ。', '学年を選ぶと、ぴったりの言葉で練習できます。登録しなくても遊べます。')
      : t('がくねんや ことばを かえられるよ', '学年や言語を変更できます');
    gradeHead.textContent = t('がくねん', '学年');
    glassHead.textContent = t('ひょうじを えらぼう', '表示を選ぶ');
    langHead.textContent = t('れんしゅうする ことば', '練習する言語');
    nameHead.textContent = t('なまえ と キャラ', 'ニックネームとキャラ');
    nameInput.placeholder = t('なまえ（なくても OK）', 'ニックネーム（任意）');
    langSeg.replaceChildren(segmented('lang', [
      { id: 'ja', label: t('にほんご（ローマじ）', '日本語（ローマ字）') },
      { id: 'en', label: t('えいご', '英語') },
    ], lang, v => { lang = v; }, { label: langHead.textContent }));
    put(goBtn, 
      button(first ? t('はじめる', 'はじめる') : t('ほぞんする', '保存する'), { kind: 'primary', size: 'lg', icon: 'play', onclick: submit, attrs: { id: 'start-go' } }),
      first ? h('a.start-login', { href: '#/account' }, icon('user', 18), t('アカウントを もっている ひと', 'アカウントをお持ちの方')) : null,
    );
  }

  function submit() {
    if (!grade) { err.textContent = t('がくねんを えらんでね', '学年を選んでください'); gradeBtns[0].focus(); return; }
    const name = nameInput.value.trim().slice(0, 12);
    if (first) chooseGlass(glass); // さわらなかった ときも、出ていた 方で 決まり
    update(x => { x.profile.grade = grade; x.profile.lang = lang; x.profile.name = name; x.profile.avatar = avatar; });
    go('menu');
  }

  paint();
  const el = h('section.start',
    !first ? h('button.btn-icon.sc-back.start-back', { type: 'button', 'aria-label': t('もどる', '戻る'), onclick: () => { sfx.click(); go('me'); } }, icon('back')) : null,
    h('div.start-hero', heroBox, h('div.start-hero-text', title, lead)),
    h('div.panel.start-panel',
      first ? glassHead : null, glassBox,
      gradeHead, gradeGrid,
      langHead, langSeg,
      nameHead,
      h('div.start-name', h('label.sr-only', { for: 'start-name' }, 'なまえ'), nameInput, h('div.av-row', { role: 'radiogroup', 'aria-label': 'キャラ' }, avatarBtns)),
      err,
      goBtn,
    ),
  );
  return { el, title: t('はじめに', 'はじめに') };
}
