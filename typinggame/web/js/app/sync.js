// ログイン中はセーブをサーバー（/api/save）と同期する。新しい方（updatedAt）を選ぶ。
import { api, post, currentUser, onUser } from './api.js';
import { get, replace, subscribe, update } from './store.js';

let rev = 0, timer = 0, busy = false, again = false, applying = false;
let status = 'idle'; // idle | syncing | ok | error | offline
const subs = new Set();
const setStatus = (s) => { status = s; subs.forEach(f => f(s)); };
export const syncStatus = () => status;
export const onSync = (fn) => { subs.add(fn); return () => subs.delete(fn); };

function adopt(remote) {
  applying = true;
  try { replace(remote); } finally { applying = false; }
}

/** サーバーと突き合わせる。force=true でアップロードも必ず試す */
export async function syncNow() {
  if (!currentUser()) return;
  if (busy) { again = true; return; }
  busy = true; setStatus('syncing');
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      const r = await api('save');
      rev = r.rev || 0;
      const local = get();
      const remote = r.save && typeof r.save === 'object' ? r.save : null;
      if (remote && (remote.updatedAt || 0) > (local.updatedAt || 0)) { adopt(remote); break; }
      if (remote && (remote.updatedAt || 0) === (local.updatedAt || 0)) break;
      try {
        const w = await post('save', { save: local, rev });
        rev = w.rev; break;
      } catch (e) {
        if (e.status === 409) continue; // 別の端末が先に書いた → 取り直して比べる
        throw e;
      }
    }
    setStatus('ok');
  } catch (e) {
    setStatus(e.code === 'offline' ? 'offline' : 'error');
  } finally {
    busy = false;
    if (again) { again = false; schedule(500); }
  }
}

export function schedule(ms = 2500) {
  if (!currentUser()) return;
  clearTimeout(timer);
  timer = setTimeout(syncNow, ms);
}

/** ログインした利用者の名前・学年を端末に反映 */
export function applyUserToProfile(u) {
  if (!u) return;
  update(s => {
    s.profile.name = u.nick || s.profile.name;
    if (u.grade >= 1 && u.grade <= 7) s.profile.grade = u.grade;
  }, { touch: false });
}

export function initSync() {
  subscribe(() => { if (!applying) schedule(); });
  onUser(u => { if (u) syncNow(); });
}
