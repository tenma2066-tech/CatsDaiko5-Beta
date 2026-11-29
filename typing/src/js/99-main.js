/* ==========================================================================
 * Main — 起動処理
 * ========================================================================== */
(function boot() {
  'use strict';
  window.addEventListener('error', (e) => Errors.report(e.error || e.message, 'window'));
  window.addEventListener('unhandledrejection', (e) => Errors.report(e.reason, 'promise'));
  try {
    App.settings = Store.loadSettings();
    App.teacher = Store.loadTeacher();
    App.profile = Store.loadProfile();
  } catch (e) {
    Errors.report(e, 'load');
    App.settings = Store.DEFAULT_SETTINGS(); App.teacher = { pinHash: '', lessonMin: 0, forceMute: false, online: true, lock: false }; App.profile = Store.DEFAULT_PROFILE();
  }
  UI.init();
  Input.init();
  FX.init(document.getElementById('fx'));
  App.applySettings();
  App.applyTheme();
  const t0 = Util.now();
  Vocab.build(VOCAB_SOURCES);
  App.vocabBuildMs = Math.round(Util.now() - t0);
  Store.openDB().catch((e) => Errors.report(e, 'idb open'));
  Progress.grantUnlocks(App.profile);

  App.bus.on('home', () => UI.show(Screens.home, {}, { root: true }));
  const unlock = () => { Sound.unlock(); };
  document.addEventListener('pointerdown', unlock, { once: true, capture: true });
  document.addEventListener('keydown', unlock, { once: true, capture: true });
  window.addEventListener('pagehide', () => App.save(true));
  document.addEventListener('visibilitychange', () => { if (document.hidden) App.save(true); });
  Store.events.on('savefail', () => UI.toast('ほぞん できなかったよ。たんまつの あきようりょうが すくないかも。バックアップを とってね。', 'warn', 6000));

  // 授業URL (#m=..&g=..) の適用（許可リストで検証）
  const h = Guard.parseHash(location.hash, { m: /^[a-z]{2,12}$/, g: /^[a-z0-9_]{2,16}$/, t: /^[0-9]{2,3}$/, gr: /^[1-6]$/, min: /^[0-9]{1,2}$/ });
  if (h.m) Screens.applyLesson(h);

  document.getElementById('boot').remove();
  UI.show(Screens.home, {}, { root: true });
  if (Store.status.recovered) UI.toast(Store.status.reason === 'backup' ? 'データが こわれていたので、ひとつまえの データに もどしたよ。' : 'データが こわれていたので、あたらしく はじめるよ。', 'warn', 6000);
  if (!Store.lsOk) UI.toast('いまの ブラウザでは データを ほぞん できないよ（プライベートモードなど）。', 'warn', 6000);
  if (!Online.handleJoinHash()) Screens.tutorial();
  Store.requestPersist();
  App.ready = true;
})();
