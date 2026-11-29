// CSP 検証用: 'self' から読み込まれたスクリプトが eval / new Function / 文字列タイマーを使えないことを確認
window.__probe = {};
try { eval('1+1'); window.__probe.eval = 'ran'; } catch (e) { window.__probe.eval = 'blocked'; }
try { new Function('return 1')(); window.__probe.fn = 'ran'; } catch (e) { window.__probe.fn = 'blocked'; }
window.__probe.timer = 'blocked'; try { setTimeout('window.__probe.timer = "ran"', 0); } catch (e) { /* blocked */ }
