/* ==========================================================================
 * App — アプリケーション状態（プロフィール・設定・先生設定）と設定の適用
 * ========================================================================== */
const App = {
  profile: null, settings: null, teacher: null, bus: new Util.Emitter(),
  inputKind: 'kbd', hasPhysicalKeys: false, playMsSinceBreak: 0, lesson: null, startedAt: Date.now(),
  save(immediate) { Store.saveProfile(this.profile, immediate); },
  saveSettings() { Store.saveSettings(this.settings); this.applySettings(); },
  motionReduced() { return this.settings.motion === 'reduce' || (this.settings.motion === 'auto' && Util.prefersReducedMotion()); },
  lowQuality() {
    if (this.settings.quality === 'low') return true;
    if (this.settings.quality === 'high') return false;
    const cores = navigator.hardwareConcurrency || 4;
    const mem = navigator.deviceMemory || 4;
    return cores <= 2 || mem <= 2;
  },
  applySettings() {
    const s = this.settings, b = document.documentElement;
    b.style.setProperty('--fs', String(s.fontScale));
    b.classList.toggle('hc', !!s.contrast);
    b.classList.toggle('cvd', !!s.cvd);
    b.classList.toggle('reduce-motion', this.motionReduced());
    b.classList.toggle('low-q', this.lowQuality());
    const mute = s.mute || (this.teacher && this.teacher.forceMute);
    Sound.configure({ sfx: s.sfx, bgm: s.bgm, mute, low: this.lowQuality() });
    FX.setLevel(this.motionReduced() ? 'off' : this.lowQuality() ? 'low' : 'high');
    this.bus.emit('settings', s);
  },
  applyTheme() {
    const t = (this.profile && this.profile.theme) || 'theme_sky';
    document.body.dataset.theme = t.replace('theme_', '');
    const host = document.getElementById('backdrop');
    if (host) { Util.clear(host); host.appendChild(Art.backdrop(t)); }
  },
  /** 学年: 設定が0なら推定 */
  grade() { return this.settings.grade || Analysis.recommend(this.profile).level || 2; },
};
