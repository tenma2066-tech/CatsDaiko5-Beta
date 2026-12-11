// パスキー（WebAuthn）。サーバーとは base64url 文字列でやりとりする。
import { post } from './api.js';

export function b64uToBuf(s) {
  const b = String(s).replace(/-/g, '+').replace(/_/g, '/');
  const pad = b.length % 4 ? '='.repeat(4 - (b.length % 4)) : '';
  const bin = atob(b + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

export function bufToB64u(buf) {
  const bytes = new Uint8Array(buf);
  let bin = '';
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function passkeySupported() {
  return !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext);
}

export async function conditionalSupported() {
  try { return passkeySupported() && !!(await PublicKeyCredential.isConditionalMediationAvailable?.()); }
  catch { return false; }
}

/** 失敗の理由を子ども向けのことばに */
export function passkeyMessage(e) {
  const n = e?.name;
  if (n === 'NotAllowedError' || n === 'AbortError') return 'パスキーは つかわなかったよ。もういちど ためせるよ';
  if (n === 'InvalidStateError') return 'この きかいの パスキーは もう とうろく されているよ';
  if (n === 'NotSupportedError' || n === 'SecurityError') return 'この きかいでは パスキーが つかえないみたい';
  return e?.message || 'パスキーが うまく いかなかったよ';
}

export async function createPasskey() {
  if (!passkeySupported()) { const e = new Error('unsupported'); e.name = 'NotSupportedError'; throw e; }
  const { options: o } = await post('passkey/register/options');
  const publicKey = {
    ...o,
    challenge: b64uToBuf(o.challenge),
    user: { ...o.user, id: b64uToBuf(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map(c => ({ ...c, id: b64uToBuf(c.id), transports: c.transports || undefined })),
  };
  const cred = await navigator.credentials.create({ publicKey });
  const r = cred.response;
  return post('passkey/register/verify', {
    id: cred.id,
    rawId: bufToB64u(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufToB64u(r.clientDataJSON),
      attestationObject: bufToB64u(r.attestationObject),
      transports: typeof r.getTransports === 'function' ? r.getTransports() : undefined,
    },
  });
}

/**
 * パスキーでログイン。conditional=true ならフォームの自動入力に出す（AbortSignal で止める）
 */
export async function loginPasskey({ conditional = false, signal } = {}) {
  const { options: o } = await post('passkey/login/options');
  const publicKey = {
    ...o,
    challenge: b64uToBuf(o.challenge),
    allowCredentials: (o.allowCredentials || []).map(c => ({ ...c, id: b64uToBuf(c.id) })),
  };
  const cred = await navigator.credentials.get({ publicKey, signal, ...(conditional ? { mediation: 'conditional' } : {}) });
  if (!cred) { const e = new Error('cancel'); e.name = 'NotAllowedError'; throw e; }
  const r = cred.response;
  return post('passkey/login/verify', {
    id: cred.id,
    rawId: bufToB64u(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufToB64u(r.clientDataJSON),
      authenticatorData: bufToB64u(r.authenticatorData),
      signature: bufToB64u(r.signature),
      userHandle: r.userHandle ? bufToB64u(r.userHandle) : null,
    },
  });
}
