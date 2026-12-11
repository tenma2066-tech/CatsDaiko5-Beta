'use strict';
/*
 * パスキー（WebAuthn）の最小限の検証（依存なし・node:crypto だけ）。
 * - attestation は求めない（"none"）。attStmt は読まずに捨てる（どの機種かは気にしない）。
 * - 公開鍵は ES256(-7) と RS256(-257) だけ。COSE → JWK にして crypto.createPublicKey で読む。
 * - 確かめること: type・challenge・origin・rpIdHash・UP フラグ・署名（ログイン時）。
 */
const crypto = require('crypto');

const b64u = (buf) => Buffer.from(buf).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
function fromB64u(s) {
  if (typeof s !== 'string' || !/^[A-Za-z0-9_-]*={0,2}$/.test(s)) throw new Error('bad base64url');
  return Buffer.from(s.replace(/=+$/, '').replace(/-/g, '+').replace(/_/g, '/'), 'base64');
}
const sha256 = (b) => crypto.createHash('sha256').update(b).digest();

/* ---------- CBOR（RFC 8949）の読み取り。必要な型だけ ---------- */
function cborDecode(buf, start = 0) {
  let pos = start, depth = 0;
  const need = (n) => { if (pos + n > buf.length) throw new Error('cbor: truncated'); };
  function readLen(info) {
    if (info < 24) return info;
    if (info === 24) { need(1); return buf[pos++]; }
    if (info === 25) { need(2); const v = buf.readUInt16BE(pos); pos += 2; return v; }
    if (info === 26) { need(4); const v = buf.readUInt32BE(pos); pos += 4; return v; }
    if (info === 27) { need(8); const v = buf.readBigUInt64BE(pos); pos += 8; if (v > BigInt(Number.MAX_SAFE_INTEGER)) throw new Error('cbor: too big'); return Number(v); }
    throw new Error('cbor: indefinite length not supported');
  }
  function item() {
    if (++depth > 16) throw new Error('cbor: too deep');
    need(1);
    const ib = buf[pos++], major = ib >> 5, info = ib & 31;
    let out;
    switch (major) {
      case 0: out = readLen(info); break;
      case 1: out = -1 - readLen(info); break;
      case 2: { const n = readLen(info); need(n); out = Buffer.from(buf.subarray(pos, pos + n)); pos += n; break; }
      case 3: { const n = readLen(info); need(n); out = buf.toString('utf8', pos, pos + n); pos += n; break; }
      case 4: { const n = readLen(info); if (n > 1024) throw new Error('cbor: array too long'); out = []; for (let i = 0; i < n; i++) out.push(item()); break; }
      case 5: {
        const n = readLen(info); if (n > 256) throw new Error('cbor: map too big');
        out = new Map();
        for (let i = 0; i < n; i++) { const k = item(); out.set(k, item()); }
        break;
      }
      case 6: readLen(info); out = item(); break;   // タグは中身だけ使う
      case 7:
        if (info === 20) out = false; else if (info === 21) out = true; else if (info === 22) out = null; else if (info === 23) out = undefined;
        else if (info === 25) { need(2); out = 0; pos += 2; }          // half float（使わない）
        else if (info === 26) { need(4); out = buf.readFloatBE(pos); pos += 4; }
        else if (info === 27) { need(8); out = buf.readDoubleBE(pos); pos += 8; }
        else throw new Error('cbor: unsupported simple');
        break;
      default: throw new Error('cbor: bad major');
    }
    depth--;
    return out;
  }
  const value = item();
  return { value, length: pos - start };
}

/* ---------- authenticatorData ---------- */
const FLAG_UP = 0x01, FLAG_UV = 0x04, FLAG_AT = 0x40, FLAG_ED = 0x80;
function parseAuthData(ad) {
  if (!Buffer.isBuffer(ad) || ad.length < 37) throw new Error('authData too short');
  const r = { rpIdHash: ad.subarray(0, 32), flags: ad[32], signCount: ad.readUInt32BE(33) };
  r.up = !!(r.flags & FLAG_UP); r.uv = !!(r.flags & FLAG_UV);
  let pos = 37;
  if (r.flags & FLAG_AT) {
    if (ad.length < pos + 18) throw new Error('attested data truncated');
    r.aaguid = ad.subarray(pos, pos + 16); pos += 16;
    const n = ad.readUInt16BE(pos); pos += 2;
    if (n < 1 || n > 1023 || ad.length < pos + n) throw new Error('bad credential id');
    r.credId = Buffer.from(ad.subarray(pos, pos + n)); pos += n;
    const { value, length } = cborDecode(ad, pos);
    r.cose = value; pos += length;
  }
  if (r.flags & FLAG_ED) { const { length } = cborDecode(ad, pos); pos += length; }
  if (pos !== ad.length) throw new Error('authData has trailing bytes');
  return r;
}

/* ---------- COSE 公開鍵 → JWK ---------- */
function coseToJwk(cose) {
  if (!(cose instanceof Map)) throw new Error('bad COSE key');
  const kty = cose.get(1), alg = cose.get(3);
  if (alg === -7) {
    const x = cose.get(-2), y = cose.get(-3);
    if (kty !== 2 || cose.get(-1) !== 1 || !Buffer.isBuffer(x) || !Buffer.isBuffer(y) || x.length !== 32 || y.length !== 32) throw new Error('bad EC2 key');
    return { alg: -7, jwk: { kty: 'EC', crv: 'P-256', x: b64u(x), y: b64u(y) } };
  }
  if (alg === -257) {
    const n = cose.get(-1), e = cose.get(-2);
    if (kty !== 3 || !Buffer.isBuffer(n) || !Buffer.isBuffer(e) || n.length < 256 || n.length > 512 || e.length < 1 || e.length > 8) throw new Error('bad RSA key');
    return { alg: -257, jwk: { kty: 'RSA', n: b64u(n), e: b64u(e) } };
  }
  throw new Error('unsupported algorithm');
}
const keyOf = (jwk) => crypto.createPublicKey({ key: jwk, format: 'jwk' });

function checkClientData(clientDataB64, type, challenge, origin) {
  const raw = fromB64u(clientDataB64);
  if (raw.length > 4096) throw new Error('clientData too long');
  let cd; try { cd = JSON.parse(raw.toString('utf8')); } catch (e) { throw new Error('clientData not JSON'); }
  if (!cd || cd.type !== type) throw new Error('wrong type');
  if (typeof cd.challenge !== 'string' || typeof challenge !== 'string') throw new Error('wrong challenge');
  const a = fromB64u(cd.challenge), b = fromB64u(challenge);
  if (a.length !== b.length || a.length === 0 || !crypto.timingSafeEqual(a, b)) throw new Error('wrong challenge');
  if (cd.origin !== origin) throw new Error('wrong origin');
  if (cd.crossOrigin === true) throw new Error('cross origin');
  return raw;
}
function checkRp(auth, rpId) {
  if (!crypto.timingSafeEqual(auth.rpIdHash, sha256(Buffer.from(rpId, 'utf8')))) throw new Error('wrong rpId');
  if (!auth.up) throw new Error('user not present');
}

/**
 * 登録の検証。cred = ブラウザの PublicKeyCredential を JSON にしたもの（バイナリは base64url）。
 * 返り値: { id, jwk, alg, signCount }
 */
function verifyRegistration(cred, { challenge, origin, rpId }) {
  if (!cred || cred.type !== 'public-key' || !cred.response) throw new Error('bad credential');
  checkClientData(cred.response.clientDataJSON, 'webauthn.create', challenge, origin);
  const att = cborDecode(fromB64u(cred.response.attestationObject)).value;
  if (!(att instanceof Map) && (typeof att !== 'object' || att === null)) throw new Error('bad attestationObject');
  const get = (k) => (att instanceof Map ? att.get(k) : att[k]);
  const fmt = get('fmt'), authData = get('authData');
  if (typeof fmt !== 'string' || !Buffer.isBuffer(authData)) throw new Error('bad attestationObject');
  const auth = parseAuthData(authData);
  checkRp(auth, rpId);
  if (!auth.credId) throw new Error('no attested credential');
  const id = b64u(auth.credId);
  if (cred.rawId !== undefined && b64u(fromB64u(String(cred.rawId))) !== id) throw new Error('rawId mismatch');
  if (cred.id !== undefined && cred.id !== id) throw new Error('id mismatch');
  const { alg, jwk } = coseToJwk(auth.cose);
  keyOf(jwk);   // 読めない鍵はここで落とす
  return { id, jwk, alg, signCount: auth.signCount };
}

/**
 * ログインの検証。key = { jwk, alg, signCount }（保存してあるもの）
 * 返り値: { signCount }
 */
function verifyAssertion(cred, { challenge, origin, rpId, key }) {
  if (!cred || cred.type !== 'public-key' || !cred.response) throw new Error('bad credential');
  const cdRaw = checkClientData(cred.response.clientDataJSON, 'webauthn.get', challenge, origin);
  const authData = fromB64u(cred.response.authenticatorData);
  const auth = parseAuthData(authData);
  checkRp(auth, rpId);
  const sig = fromB64u(cred.response.signature);
  if (sig.length < 8 || sig.length > 1024) throw new Error('bad signature');
  const data = Buffer.concat([authData, sha256(cdRaw)]);
  let ok;
  if (key.alg === -7) ok = crypto.verify('sha256', data, { key: keyOf(key.jwk), dsaEncoding: 'der' }, sig);
  else if (key.alg === -257) ok = crypto.verify('sha256', data, { key: keyOf(key.jwk), padding: crypto.constants.RSA_PKCS1_PADDING }, sig);
  else throw new Error('unsupported algorithm');
  if (!ok) throw new Error('bad signature');
  // 回数（signCount）。両方 0 でなく、増えていなければ複製の疑い → 断る。0 のままの認証器は許す
  if (auth.signCount !== 0 && (key.signCount || 0) !== 0 && auth.signCount <= key.signCount) throw new Error('signCount went backwards');
  return { signCount: auth.signCount };
}

module.exports = { b64u, fromB64u, sha256, cborDecode, parseAuthData, coseToJwk, verifyRegistration, verifyAssertion };
