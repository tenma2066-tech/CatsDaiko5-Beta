// サーバー API（同じオリジンの /api/*）。つながらないときは offline として扱う。
export class ApiError extends Error {
  constructor(status, code, message) { super(message || code); this.status = status; this.code = code; }
}

const OFFLINE_MSG = 'サーバーに つながらないよ。おためしモードで あそべるよ';

export async function api(path, { method, body, signal } = {}) {
  let res;
  try {
    res = await fetch('/api/' + path, {
      method: method || (body ? 'POST' : 'GET'),
      headers: body !== undefined || method === 'POST' ? { 'Content-Type': 'application/json' } : {},
      body: body !== undefined ? JSON.stringify(body) : method === 'POST' ? '{}' : undefined,
      credentials: 'same-origin',
      cache: 'no-store',
      signal,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError(0, 'offline', OFFLINE_MSG);
  }
  let data = null;
  try { data = await res.json(); } catch { /* 本文なし・HTML */ }
  if (!res.ok || !data || data.ok === false) {
    const code = data?.error || (res.status === 404 ? 'offline' : 'server');
    const msg = data?.message || (code === 'offline' ? OFFLINE_MSG : 'うまく いかなかったよ。もういちど ためしてね');
    throw new ApiError(res.status, code, msg);
  }
  return data;
}

export const post = (path, body = {}) => api(path, { method: 'POST', body });

/* ---- ログイン中の利用者 ---- */
let me = null;
let online = null; // null=未確認
const subs = new Set();

export function currentUser() { return me; }
export function isOnline() { return online; }
export function setUser(u) { me = u || null; subs.forEach(f => f(me)); }
export function onUser(fn) { subs.add(fn); return () => subs.delete(fn); }

export async function refreshMe() {
  try {
    const r = await api('me');
    online = true;
    setUser(r.user);
  } catch (e) {
    online = e.status === 401 || e.status === 403 ? true : false;
    setUser(null);
  }
  return me;
}
