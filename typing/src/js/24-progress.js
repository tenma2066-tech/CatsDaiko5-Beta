/* ==========================================================================
 * Progress — 長く遊びたくなる仕組み（射幸性なし・課金なし・連続ログイン要求なし）
 *  経験値/レベル/称号/実績(隠し含む)/スター(固定価格のおみせ)/ペット育成/スキルツリー/
 *  デイリー・ウィークリー/季節イベント/図鑑。報酬は「速さ」だけでなく正確さ・努力・上達・苦手克服にも。
 * ========================================================================== */
const Progress = (() => {
  'use strict';

  const ITEMS = [
    // テーマ（背景）
    { id: 'theme_sky', type: 'theme', name: 'あおぞら', price: 0 },
    { id: 'theme_forest', type: 'theme', name: 'もりのなか', price: 60 },
    { id: 'theme_sea', type: 'theme', name: 'うみべ', price: 60 },
    { id: 'theme_candy', type: 'theme', name: 'おかしのくに', price: 120 },
    { id: 'theme_night', type: 'theme', name: 'ほしのよる', unlock: 'lv:8' },
    { id: 'theme_space', type: 'theme', name: 'うちゅう', unlock: 'lv:15' },
    { id: 'theme_castle', type: 'theme', name: 'にじのおしろ', unlock: 'story:8' },
    { id: 'theme_sakura', type: 'theme', name: 'さくら', season: 'spring', price: 150 },
    { id: 'theme_summer', type: 'theme', name: 'なつまつり', season: 'summer', price: 150 },
    { id: 'theme_autumn', type: 'theme', name: 'もみじ', season: 'autumn', price: 150 },
    { id: 'theme_snow', type: 'theme', name: 'ゆきげしき', season: 'winter', price: 150 },
    // ぼうし
    { id: 'hat_none', type: 'hat', name: 'なし', price: 0 },
    { id: 'hat_cap', type: 'hat', name: 'キャップ', price: 30 },
    { id: 'hat_ribbon', type: 'hat', name: 'リボン', price: 30 },
    { id: 'hat_leaf', type: 'hat', name: 'はっぱ', price: 40 },
    { id: 'hat_phones', type: 'hat', name: 'ヘッドホン', price: 80 },
    { id: 'hat_star', type: 'hat', name: 'ほしかざり', unlock: 'ach:a_combo50' },
    { id: 'hat_crown', type: 'hat', name: 'おうかん', unlock: 'ach:a_story_all' },
    { id: 'hat_grad', type: 'hat', name: 'はかせぼう', unlock: 'ach:a_acc100' },
    { id: 'hat_sakura', type: 'hat', name: 'さくらのかみかざり', season: 'spring', price: 90 },
    { id: 'hat_straw', type: 'hat', name: 'むぎわらぼうし', season: 'summer', price: 90 },
    { id: 'hat_witch', type: 'hat', name: 'まほうつかいのぼうし', season: 'autumn', price: 90 },
    { id: 'hat_santa', type: 'hat', name: 'あかいぼうし', season: 'winter', price: 90 },
    // アクセサリー
    { id: 'acc_none', type: 'acc', name: 'なし', price: 0 },
    { id: 'acc_glasses', type: 'acc', name: 'まるめがね', price: 40 },
    { id: 'acc_scarf', type: 'acc', name: 'マフラー', price: 50 },
    { id: 'acc_bow', type: 'acc', name: 'ちょうネクタイ', price: 50 },
    { id: 'acc_cape', type: 'acc', name: 'ヒーローマント', unlock: 'ach:a_boss5' },
    { id: 'acc_wand', type: 'acc', name: 'ほしのステッキ', unlock: 'lv:20' },
    // からだの色
    { id: 'color_coral', type: 'color', name: 'さんごいろ', price: 0 },
    { id: 'color_mint', type: 'color', name: 'ミント', price: 20 },
    { id: 'color_sky', type: 'color', name: 'そらいろ', price: 20 },
    { id: 'color_lemon', type: 'color', name: 'レモン', price: 20 },
    { id: 'color_grape', type: 'color', name: 'ぶどう', price: 40 },
    { id: 'color_choco', type: 'color', name: 'チョコ', price: 40 },
    { id: 'color_rainbow', type: 'color', name: 'にじいろ', unlock: 'lv:30' },
  ];
  const ITEM = Object.fromEntries(ITEMS.map(i => [i.id, i]));

  const TITLES = {
    t_new: 'はじめての ぼうけんしゃ', t_lv5: 'みならい タイパー', t_lv10: 'ベテラン タイパー', t_lv20: 'キーボード マスター', t_lv40: 'でんせつの ゆび',
    t_acc: 'ていねい名人', t_speed: 'かぜの ゆび', t_combo: 'コンボ キング', t_effort: 'コツコツ名人', t_weak: 'にがて こくふくし',
    t_boss: 'ボス ハンター', t_hero: 'しまの ヒーロー', t_explorer: 'うちゅう たんけんか', t_treasure: 'おたから はかせ', t_friend: 'なかよし プレイヤー',
    t_word: 'ことば コレクター', t_grow: 'ぐんぐん のびざかり', t_night: 'よぞらの ゆうしゃ', t_time: 'ときを とりもどした ゆうしゃ', t_shiri: 'しりとり めいじん', t_gear: 'でんせつの そうび',
  };

  /* 実績: check(ctx) ctx = { p: profile, s: summary, mode, ex: モード固有の結果 } */
  const ACH = [
    { id: 'a_first', name: 'はじめの いっぽ', desc: '1かい あそぶ', check: c => c.p.totals.plays >= 1 },
    { id: 'a_plays10', name: 'あそびなれてきた', desc: '10かい あそぶ', check: c => c.p.totals.plays >= 10 },
    { id: 'a_plays50', name: 'コツコツ 50かい', desc: '50かい あそぶ', title: 't_effort', check: c => c.p.totals.plays >= 50 },
    { id: 'a_days5', name: '5日 れんしゅう', desc: 'べつべつの 日に 5日 あそぶ（れんぞくで なくて OK）', check: c => c.p.totals.days >= 5 },
    { id: 'a_days20', name: '20日 れんしゅう', desc: 'べつべつの 日に 20日 あそぶ', check: c => c.p.totals.days >= 20 },
    { id: 'a_keys1k', name: '1000キー', desc: 'あわせて 1000キー うつ', check: c => c.p.totals.keys >= 1000 },
    { id: 'a_keys10k', name: '1まんキー', desc: 'あわせて 10000キー うつ', check: c => c.p.totals.keys >= 10000 },
    { id: 'a_keys100k', name: '10まんキー', desc: 'あわせて 100000キー うつ', check: c => c.p.totals.keys >= 100000 },
    { id: 'a_words500', name: 'ことば 500こ', desc: 'あわせて 500こ ことばを うつ', title: 't_word', check: c => c.p.totals.words >= 500 },
    { id: 'a_acc95', name: 'ていねいに うてた', desc: '30キー いじょうで せいかくりつ 95%', check: c => c.s && c.s.correct >= 30 && c.s.acc >= 95 },
    { id: 'a_acc100', name: 'パーフェクト！', desc: '50キー いじょうで ミス 0', title: 't_acc', check: c => c.s && c.s.correct >= 50 && c.s.miss === 0 },
    { id: 'a_kpm60', name: 'すいすい', desc: 'KPM 60 いじょう', check: c => c.s && c.s.kpm >= 60 && c.s.correct >= 30 },
    { id: 'a_kpm120', name: 'すばやい ゆび', desc: 'KPM 120 いじょう', check: c => c.s && c.s.kpm >= 120 && c.s.correct >= 50 },
    { id: 'a_kpm200', name: 'かぜの ゆび', desc: 'KPM 200 いじょう', title: 't_speed', check: c => c.s && c.s.kpm >= 200 && c.s.correct >= 80 },
    { id: 'a_kpm300', name: 'いなずまの ゆび', desc: 'KPM 300 いじょう', check: c => c.s && c.s.kpm >= 300 && c.s.correct >= 100 },
    { id: 'a_combo50', name: '50コンボ', desc: 'ミスなしで 50キー れんぞく', check: c => c.s && c.s.combo >= 50 },
    { id: 'a_combo200', name: '200コンボ', desc: 'ミスなしで 200キー れんぞく', title: 't_combo', check: c => c.s && c.s.combo >= 200 },
    { id: 'a_weak5', name: 'にがてに ちょうせん', desc: 'にがて こくふくモードを 5かい', title: 't_weak', check: c => (c.p.season.weakPlays || 0) >= 5 },
    { id: 'a_grow', name: 'ぐんぐん のびてる', desc: 'さいきんの KPM が あがってきている', title: 't_grow', check: c => c.p.history.length >= 6 && Analysis.trend(c.p.history) > 2 },
    { id: 'a_boss1', name: 'はじめての ボスげきは', desc: 'ボスを たおす', check: c => c.p.totals.bossWins >= 1 },
    { id: 'a_boss5', name: 'ボス ハンター', desc: 'ボスを 5たい たおす', title: 't_boss', check: c => c.p.totals.bossWins >= 5 },
    { id: 'a_story3', name: 'ぼうけんの とちゅう', desc: 'ストーリー 3しょう クリア', check: c => c.p.story >= 3 },
    { id: 'a_story_all', name: 'しまの ヒーロー', desc: 'ストーリーを さいごまで クリア', title: 't_hero', check: c => c.p.story >= 8 },
    { id: 'a_story2', name: 'ときを とりもどした', desc: 'ストーリー だい2ぶを さいごまで クリア', title: 't_time', check: c => c.p.story >= 12 },
    { id: 'a_gear', name: 'にじの けん', desc: 'RPGで さいこうの けんを てにいれる', title: 't_gear', check: c => c.p.gear && c.p.gear.w >= 4 },
    { id: 'a_shiri20', name: 'しりとり 20れんさ', desc: 'しりとり タイピングで 20こ つなぐ', title: 't_shiri', check: c => c.ex && c.ex.chain >= 20 },
    { id: 'a_rpg10', name: 'ダンジョン 10かい', desc: 'RPGで 10かいに とうたつ', check: c => c.p.rpg >= 10 },
    { id: 'a_space', name: 'わくせい はっけん', desc: 'うちゅうたんけんで わくせいを 5つ はっけん', title: 't_explorer', check: c => (c.p.season.planets || 0) >= 5 },
    { id: 'a_treasure', name: 'おたから はっけん', desc: 'たからさがしで おたからを 10こ', title: 't_treasure', check: c => (c.p.season.treasures || 0) >= 10 },
    { id: 'a_zukan10', name: 'ずかん 10しゅ', desc: 'モンスターずかんを 10しゅるい', check: c => Object.keys(c.p.zukan).length >= 10 },
    { id: 'a_online', name: 'なかよし たいせん', desc: 'オンラインで あそぶ', title: 't_friend', check: c => c.mode === 'online' },
    { id: 'a_pet2', name: 'ペットが そだった', desc: 'ペットを 2だんかい めまで そだてる', check: c => c.p.pet.stage >= 2 },
    { id: 'a_lv10', name: 'レベル 10', desc: 'レベル 10 に なる', check: c => c.p.level >= 10 },
    { id: 'a_lv30', name: 'レベル 30', desc: 'レベル 30 に なる', check: c => c.p.level >= 30 },
    // 隠し実績
    { id: 'h_night', name: 'よふかしは ほどほどに', desc: '夜 9時〜朝5時に あそんだ（早く ねようね）', hidden: true, title: 't_night', check: c => { const h = new Date().getHours(); return h >= 21 || h < 5; } },
    { id: 'h_slow', name: 'あわてない あわてない', desc: 'ゆっくりでも ミス 0 で クリア', hidden: true, check: c => c.s && c.s.miss === 0 && c.s.kpm < 60 && c.s.correct >= 20 },
    { id: 'h_comeback', name: 'さいごまで あきらめない', desc: 'のこりHP 1で ボスを たおす', hidden: true, check: c => c.ex && c.ex.bossWin && c.ex.hp === 1 },
    { id: 'h_kunrei', name: 'ローマ字 はかせ', desc: 'し・ち・つ を 2とおりの うちかたで うった', hidden: true, check: c => ['si', 'shi'].every(r => c.p.season['r_' + r]) },
    { id: 'h_rest', name: 'じょうずな きゅうけい', desc: 'きゅうけい がめんで しっかり やすんだ', hidden: true, check: c => (c.p.season.rested || 0) >= 1 },
  ];
  const ACHMAP = Object.fromEntries(ACH.map(a => [a.id, a]));

  const SKILLS = [
    { id: 's_star', name: 'スターあつめ', desc: 'もらえる スター +10%', max: 3, req: null },
    { id: 's_hp', name: 'がんじょう', desc: 'RPG・ボスで HP +1', max: 3, req: 's_star' },
    { id: 's_crit', name: 'かいしんの いちげき', desc: 'ミスなしの ことばは こうげき +20%', max: 3, req: 's_hp' },
    { id: 's_guard', name: 'コンボまもり', desc: '1つの ことばで 1かいめの ミスは コンボが きれない', max: 1, req: 's_crit' },
    { id: 's_time', name: 'じかんの めぐみ', desc: 'サバイバル・むげんで スタートじかん +3びょう', max: 3, req: 's_star' },
    { id: 's_fuel', name: 'エコエンジン', desc: 'うちゅうたんけんの ねんりょうが へりにくい', max: 3, req: 's_time' },
    { id: 's_radar', name: 'たからレーダー', desc: 'たからさがしの ヒントが くわしく なる', max: 2, req: 's_time' },
  ];
  const SKILLMAP = Object.fromEntries(SKILLS.map(s => [s.id, s]));
  const skill = (p, id) => (p.skills && p.skills[id]) || 0;
  function canLearn(p, id) {
    const s = SKILLMAP[id]; if (!s) return false;
    if (skill(p, id) >= s.max || p.skillPts <= 0) return false;
    return !s.req || skill(p, s.req) >= 1;
  }
  function learn(p, id) { if (!canLearn(p, id)) return false; p.skills[id] = skill(p, id) + 1; p.skillPts--; return true; }

  // ---- デイリー・ウィークリー ----
  const DAILY = [
    { id: 'd_play3', name: '3かい あそぶ', goal: 3, key: 'plays', reward: 15 },
    { id: 'd_acc95', name: 'せいかくりつ 95%いじょうで クリア', goal: 1, key: 'acc95', reward: 20 },
    { id: 'd_words30', name: 'ことばを 30こ うつ', goal: 30, key: 'words', reward: 15 },
    { id: 'd_weak', name: 'にがて こくふくを 1かい', goal: 1, key: 'weak', reward: 20 },
    { id: 'd_combo30', name: '30コンボ を だす', goal: 1, key: 'combo30', reward: 15 },
    { id: 'd_time5', name: 'あわせて 5ふん れんしゅう', goal: 300, key: 'sec', reward: 15 },
    { id: 'd_keys500', name: '500キー うつ', goal: 500, key: 'keys', reward: 15 },
    { id: 'd_game', name: 'ゲームモードで あそぶ', goal: 1, key: 'game', reward: 10 },
    { id: 'd_basic', name: 'れんしゅうモードで あそぶ', goal: 1, key: 'basic', reward: 10 },
  ];
  const WEEKLY = [
    { id: 'w_play15', name: '15かい あそぶ', goal: 15, key: 'plays', reward: 60 },
    { id: 'w_words300', name: 'ことばを 300こ うつ', goal: 300, key: 'words', reward: 60 },
    { id: 'w_acc5', name: '95%いじょうで 5かい クリア', goal: 5, key: 'acc95', reward: 70 },
    { id: 'w_keys5k', name: '5000キー うつ', goal: 5000, key: 'keys', reward: 60 },
    { id: 'w_boss', name: 'ボスを 2たい たおす', goal: 2, key: 'boss', reward: 60 },
  ];
  function missionsFor(list, seedKey, n) {
    const rnd = Util.seeded(Util.hashStr(seedKey));
    return Util.shuffle(list.slice(), rnd).slice(0, n);
  }
  const todayMissions = () => missionsFor(DAILY, 'd' + Util.todayKey(), 3);
  const weekMissions = () => missionsFor(WEEKLY, 'w' + Util.weekKey(), 3);

  // ---- 季節イベント（季節が終わってもアイテムは「おみせ」で入手可：取り逃しの不安を作らない） ----
  function season(d = new Date()) {
    const m = d.getMonth() + 1;
    if (m >= 3 && m <= 5) return { id: 'spring', name: 'はるの おはなみ フェス', genres: ['plant', 'season', 'event'], decor: 'petal', color: '#FF9EC0' };
    if (m >= 6 && m <= 8) return { id: 'summer', name: 'なつの うみと はなび', genres: ['sea', 'insect', 'season', 'event'], decor: 'bubble', color: '#4FC3F7' };
    if (m >= 9 && m <= 11) return { id: 'autumn', name: 'あきの みのり まつり', genres: ['food', 'plant', 'season', 'event'], decor: 'leaf', color: '#FF9B42' };
    return { id: 'winter', name: 'ふゆの ゆきあそび', genres: ['season', 'event', 'nature'], decor: 'snow', color: '#9FC9FF' };
  }
  const SEASON_GOAL = 40;

  // ---- レベル ----
  const need = (lv) => Math.round(60 + lv * 35 + lv * lv * 3);
  function titleForLevel(lv) { return lv >= 40 ? 't_lv40' : lv >= 20 ? 't_lv20' : lv >= 10 ? 't_lv10' : lv >= 5 ? 't_lv5' : null; }

  // ---- ペット ----
  const PET_STAGES = [0, 100, 600, 2000, 6000];
  function petKind(p) {
    const h = p.history.slice(-20);
    if (!h.length) return 'morimori';
    const acc = h.reduce((a, s) => a + s.acc, 0) / h.length;
    const kpm = h.reduce((a, s) => a + s.kpm, 0) / h.length;
    if (kpm >= 140) return 'hayate';
    if (acc >= 95) return 'kirari';
    return 'morimori';
  }
  const PET_NAMES = { egg: 'たまご', baby: 'ちびポコ', morimori: 'もりもりポコ', kirari: 'きらりポコ', hayate: 'はやてポコ' };
  function feedPet(p) {
    const today = Util.todayKey();
    if (p.season.feedDay !== Util.hashStr(today) % 1e6) { p.season.feedDay = Util.hashStr(today) % 1e6; p.season.feedCount = 0; }
    if ((p.season.feedCount || 0) >= 3) return { ok: false, msg: 'きょうは もう おなか いっぱい だって。また あしたね。' };
    if (p.stars < 5) return { ok: false, msg: 'スターが 5こ ひつようだよ。' };
    p.stars -= 5; p.season.feedCount = (p.season.feedCount || 0) + 1; p.pet.fed++;
    const ev = addPetXp(p, 25);
    return { ok: true, msg: 'おいしそうに たべたよ！', ev };
  }
  function addPetXp(p, n) {
    p.pet.xp += Math.round(n);
    let ev = null;
    while (p.pet.stage < 4 && p.pet.xp >= PET_STAGES[p.pet.stage + 1]) {
      p.pet.stage++;
      if (p.pet.stage === 1) p.pet.kind = 'baby';
      if (p.pet.stage === 2) p.pet.kind = petKind(p);
      ev = { stage: p.pet.stage, kind: p.pet.kind };
    }
    return ev;
  }

  // ---- アイテム ----
  function unlockedByRule(p, it) {
    if (!it.unlock) return false;
    const [k, v] = it.unlock.split(':');
    if (k === 'lv') return p.level >= +v;
    if (k === 'story') return p.story >= +v;
    if (k === 'ach') return !!p.ach[v];
    return false;
  }
  function grantUnlocks(p) {
    const got = [];
    for (const it of ITEMS) if (!p.items.includes(it.id) && unlockedByRule(p, it)) { p.items.push(it.id); got.push(it); }
    return got;
  }
  function buy(p, id) {
    const it = ITEM[id];
    if (!it || p.items.includes(id) || it.price === undefined) return { ok: false, msg: 'かえないよ。' };
    if (p.stars < it.price) return { ok: false, msg: `スターが ${it.price - p.stars}こ たりないよ。` };
    p.stars -= it.price; p.items.push(id);
    return { ok: true, msg: `「${it.name}」を てにいれた！` };
  }
  function equip(p, id) {
    const it = ITEM[id]; if (!it || !p.items.includes(id)) return false;
    if (it.type === 'theme') p.theme = id;
    else if (it.type === 'hat') p.avatar.hat = id.slice(4);
    else if (it.type === 'acc') p.avatar.acc = id.slice(4);
    else if (it.type === 'color') p.avatar.color = id.slice(6);
    return true;
  }

  function bumpMission(state, list, key, n) {
    for (const m of list) {
      if (m.key !== key || state.done.includes(m.id)) continue;
      state.prog[m.id] = (state.prog[m.id] || 0) + n;
    }
  }

  /**
   * プレイ結果を反映して報酬を計算する。
   * ctx = { mode, cat:'basic'|'game'|'versus', summary, ex, weakMode, bestKey }
   */
  function award(p, ctx) {
    const s = ctx.summary;
    const out = { xp: 0, stars: 0, levelUps: [], ach: [], items: [], titles: [], missions: [], pet: null, best: false, breakdown: [] };
    if (!s) return out;
    const today = Util.todayKey();
    if (p.totals.lastDay !== today) { p.totals.days++; p.totals.lastDay = today; }
    p.totals.plays++; p.totals.keys += s.correct; p.totals.words += s.words; p.totals.ms += s.ms;
    if (ctx.ex && ctx.ex.bossWin) p.totals.bossWins++;
    if (s.miss === 0 && s.correct >= 20) p.totals.perfect++;

    // 経験値: うった量 + 正確さ + がんばった時間 + 上達 + 苦手挑戦
    const base = Math.round(s.correct * 0.5 + s.words * 2);
    const accBonus = s.correct >= 20 ? Math.round(Math.max(0, s.acc - 85) * 2) : 0;
    const effort = Math.round(Math.min(s.ms, 600000) / 10000);
    let improve = 0;
    if (ctx.bestKey) {
      const prev = p.best[ctx.bestKey];
      const score = ctx.score ?? s.kpm;
      if (!prev || score > prev.score) {
        if (prev) improve = 30;
        p.best[ctx.bestKey] = { score, kpm: s.kpm, acc: s.acc, t: Date.now() };
        out.best = !!prev || score > 0;
      }
    }
    const weakBonus = ctx.weakMode ? Math.round(base * 0.3) + 10 : 0;
    out.breakdown = [['うった りょう', base], ['ていねいさ', accBonus], ['がんばった じかん', effort], ['じこベスト こうしん', improve], ['にがて ちょうせん', weakBonus]].filter(b => b[1] > 0);
    out.xp = base + accBonus + effort + improve + weakBonus;
    out.stars = Math.round((out.xp / 8) * (1 + 0.1 * skill(p, 's_star')));
    p.xp += out.xp; p.stars += out.stars;
    while (p.xp >= need(p.level)) {
      p.xp -= need(p.level); p.level++; p.skillPts++;
      out.levelUps.push(p.level);
      const t = titleForLevel(p.level); if (t && !p.titles.includes(t)) { p.titles.push(t); out.titles.push(t); }
    }
    out.pet = addPetXp(p, out.xp * 0.6);

    // 履歴
    p.history.push(s); if (p.history.length > 300) p.history.splice(0, p.history.length - 300);
    if (ctx.weakMode) p.season.weakPlays = (p.season.weakPlays || 0) + 1;

    // ミッション
    if (p.daily.day !== today) p.daily = { day: today, done: [], prog: {} };
    const wk = Util.weekKey();
    if (p.weekly.week !== wk) p.weekly = { week: wk, done: [], prog: {}, day: '' };
    const dl = todayMissions(), wl = weekMissions();
    const bumps = { plays: 1, words: s.words, keys: s.correct, sec: Math.round(s.ms / 1000), acc95: (s.acc >= 95 && s.correct >= 20) ? 1 : 0,
      weak: ctx.weakMode ? 1 : 0, combo30: s.combo >= 30 ? 1 : 0, game: ctx.cat === 'game' ? 1 : 0, basic: ctx.cat === 'basic' ? 1 : 0, boss: ctx.ex && ctx.ex.bossWin ? 1 : 0 };
    for (const k of Object.keys(bumps)) if (bumps[k]) { bumpMission(p.daily, dl, k, bumps[k]); bumpMission(p.weekly, wl, k, bumps[k]); }
    for (const [state, list] of [[p.daily, dl], [p.weekly, wl]]) {
      for (const m of list) if (!state.done.includes(m.id) && (state.prog[m.id] || 0) >= m.goal) { state.done.push(m.id); p.stars += m.reward; out.missions.push(m); }
    }
    // 季節イベント: 季節のジャンルの言葉を打つ
    const se = season();
    if (ctx.genre && se.genres.includes(ctx.genre)) p.season['ev_' + se.id] = (p.season['ev_' + se.id] || 0) + s.words;

    // 実績
    const cctx = { p, s, mode: ctx.mode, ex: ctx.ex };
    for (const a of ACH) {
      if (p.ach[a.id]) continue;
      let ok = false;
      try { ok = !!a.check(cctx); } catch (e) { Errors.report(e, 'ach ' + a.id); }
      if (ok) { p.ach[a.id] = Date.now(); out.ach.push(a); if (a.title && !p.titles.includes(a.title)) { p.titles.push(a.title); out.titles.push(a.title); } }
    }
    out.items = grantUnlocks(p);
    return out;
  }

  /** 季節イベントの達成で、季節のぼうしを無料でもらえる */
  function claimSeason(p) {
    const se = season();
    const n = p.season['ev_' + se.id] || 0;
    const hat = ITEMS.find(i => i.type === 'hat' && i.season === se.id);
    if (n < SEASON_GOAL || !hat || p.items.includes(hat.id)) return null;
    p.items.push(hat.id);
    return hat;
  }

  return { ITEMS, ITEM, TITLES, ACH, ACHMAP, SKILLS, SKILLMAP, skill, canLearn, learn, award, need, todayMissions, weekMissions, season, SEASON_GOAL, claimSeason, feedPet, PET_NAMES, PET_STAGES, buy, equip, grantUnlocks };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Progress;
