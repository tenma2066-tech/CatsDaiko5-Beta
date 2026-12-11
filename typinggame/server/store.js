'use strict';
/*
 * 保存（JSON ファイル。依存なし）。
 * - 本体（アカウント・パスキー・スコア）は TYPING_DATA_DIR/typing.json。変更は 300ms まとめて書く。
 * - 記録（端末のプロフィール一式・最大 256KB）は人ごとに TYPING_DATA_DIR/saves/<uid>.json。すぐ書く。
 * - 書き込みは必ず「一時ファイル → rename」（途中で落ちても壊れた JSON を残さない）。ファイルは 0600。
 */
const fs = require('fs');
const path = require('path');

function writeAtomic(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const tmp = file + '.' + process.pid + '.tmp';
  fs.writeFileSync(tmp, text, { mode: 0o600 });
  fs.renameSync(tmp, file);
}

function create(dataDir) {
  const file = path.join(dataDir, 'typing.json');
  const saveDir = path.join(dataDir, 'saves');
  let db = null;
  try { db = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) {
    if (e.code !== 'ENOENT') console.error('typing.json を読めませんでした（空で始めます）:', e.message);
  }
  if (!db || typeof db !== 'object') db = {};
  if (!db.users || typeof db.users !== 'object') db.users = {};
  if (!db.scores || typeof db.scores !== 'object') db.scores = {};
  if (!db.scores.all || typeof db.scores.all !== 'object') db.scores.all = {};
  if (!db.scores.week || typeof db.scores.week !== 'object') db.scores.week = { id: '', data: {} };
  db.v = 1;

  let dirty = false, timer = null;
  function flush() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (!dirty) return;
    dirty = false;
    try { writeAtomic(file, JSON.stringify(db)); } catch (e) { console.error('typing.json の保存に失敗:', e.message); dirty = true; }
  }
  function save() {
    dirty = true;
    if (!timer) { timer = setTimeout(flush, 300); if (timer.unref) timer.unref(); }
  }

  const saveFile = (uid) => {
    if (!/^u_[0-9a-f]{16}$/.test(uid)) throw new Error('bad uid');
    return path.join(saveDir, uid + '.json');
  };
  function readSave(uid) {
    try { return JSON.parse(fs.readFileSync(saveFile(uid), 'utf8')); } catch (e) { return null; }
  }
  function writeSave(uid, obj) { writeAtomic(saveFile(uid), JSON.stringify(obj)); }
  function deleteSave(uid) { try { fs.unlinkSync(saveFile(uid)); } catch (e) { /* もとから無い */ } }

  return { db, save, flush, readSave, writeSave, deleteSave, dataDir };
}

module.exports = { create, writeAtomic };
