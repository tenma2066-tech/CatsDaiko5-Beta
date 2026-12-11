// 英語のよみあげ（Web Speech API の speechSynthesis）。使えないブラウザでは何もしない。
let voice = null, watching = false;

export function canSpeak() {
  try { return typeof window.speechSynthesis === 'object' && !!window.speechSynthesis && typeof window.SpeechSynthesisUtterance === 'function'; }
  catch { return false; }
}

function pickVoice() {
  try {
    const vs = window.speechSynthesis.getVoices() || [];
    voice = vs.find(v => /^en[-_]US$/i.test(v.lang) && /google|samantha|alex|aria|jenny/i.test(v.name))
      || vs.find(v => /^en[-_]US$/i.test(v.lang)) || vs.find(v => /^en\b/i.test(v.lang)) || null;
  } catch { voice = null; }
}

function watch() {
  if (watching || !canSpeak()) return;
  watching = true;
  pickVoice();
  try { window.speechSynthesis.addEventListener?.('voiceschanged', pickVoice); } catch { /* 古いブラウザ */ }
}

/** text を英語で よむ。slow で ゆっくり。よめたら true */
export function speak(text, { slow = false } = {}) {
  if (!canSpeak() || !text) return false;
  watch();
  try {
    const s = window.speechSynthesis;
    s.cancel();
    const u = new window.SpeechSynthesisUtterance(String(text));
    u.lang = 'en-US';
    if (voice) u.voice = voice;
    u.rate = slow ? 0.6 : 0.9;
    u.pitch = 1;
    s.speak(u);
    return true;
  } catch { return false; }
}

export function stopSpeaking() { try { if (canSpeak()) window.speechSynthesis.cancel(); } catch { /* noop */ } }
